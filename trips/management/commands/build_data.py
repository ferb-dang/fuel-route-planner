"""Rebuild the two geocoding files from a GeoNames US dump.

    curl -O https://download.geonames.org/export/dump/US.zip && unzip US.zip US.txt
    python manage.py build_data US.txt

Writes data/station_places.csv (coordinates for every town in the price list) and
data/us_places.tsv.gz (the "City, ST" gazetteer). Only needed when the price list
gains new towns. Data: GeoNames (https://www.geonames.org), CC BY 4.0.
"""

import collections
import csv
import gzip
import io
import re
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from trips.services.places import US_STATES, place_key

ADMIN_AFFIX = re.compile(
    r"^(charter township|township|town|city|village|borough) of | (charter township|township|town|borough|village)$",
    re.I,
)

# ---------------------------------------------------------------- manual fixes
# (city, state) -> geonameid, for names no rule can derive.
ALIASES = {
    ("Pueblo Of Acoma", "NM"): "7728145",  # "Sky City Casino", on I-40 exit 102
}

# Gazetteer-only: what people type for a place GeoNames files under another name.
# (Otherwise "New York" falls to the "City of New York" admin polygon centroid.)
USER_ALIASES = {
    ("New York", "NY"): "5128581",  # "New York City"
    ("NYC", "NY"): "5128581",
}

# (city, state) -> county FIPS (GeoNames admin2). Same name several times in one
# state and "largest population" picks the wrong one for the station's highway.
STATION_COUNTY = {
    ("Antioch", "TN"): "037", ("Baker", "FL"): "091", ("Belmont", "OH"): "013",
    ("Cedar Grove", "TN"): "017", ("Centerville", "IA"): "007", ("Clay Center", "KS"): "027",
    ("Coldwater", "MS"): "137", ("Denmark", "TN"): "113", ("Elgin", "SC"): "055",
    ("Fairfield", "IL"): "191", ("Geneva", "OH"): "007", ("Genoa", "OH"): "123",
    ("Georgetown", "IN"): "043", ("Holly Springs", "MS"): "093", ("Lake Butler", "FL"): "125",
    ("Lawrenceville", "PA"): "117", ("Liberty", "PA"): "117", ("Midway", "FL"): "039",
    ("Morehead", "KY"): "205", ("Mount Vernon", "KY"): "203", ("Oak Grove", "KY"): "047",
    ("Pleasant Hill", "NC"): "131", ("Ridgeway", "VA"): "089", ("Troy", "PA"): "015",
    ("Union Grove", "NC"): "097",
}

Place = collections.namedtuple("Place", "gid name ascii alts lat lon cls code state county pop")
DEAD = {"PPLQ", "PPLH", "PPLW", "PPLCH"}  # abandoned / historical / destroyed


def rank(p):
    """Lower is better: unpopulated neighbourhoods last, then population, then #alternate names."""
    n_alts = p.alts.count(",") + 1 if p.alts else 0
    return (p.code == "PPLX" and p.pop == 0, -p.pop, -n_alts, int(p.gid))


def read_stations(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    pairs = collections.Counter(
        (r["City"].strip(), r["State"].strip()) for r in rows if r["State"].strip() in US_STATES
    )
    return rows, pairs


def read_geonames(path, wanted_keys):
    populated, admin, other = [], [], []
    alias_ids = set(ALIASES.values())
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            c = line.rstrip("\n").split("\t")
            state, cls, code = c[10], c[6], c[7]
            if state not in US_STATES:
                continue
            is_p = cls == "P" and code not in DEAD
            is_a = cls == "A" and code in ("ADM3", "ADMD")
            is_other = not is_p and not is_a and (
                c[0] in alias_ids
                or (cls in ("S", "L", "R", "T") and (place_key(c[1]), state) in wanted_keys)
            )
            if not (is_p or is_a or is_other):
                continue
            p = Place(c[0], c[1], c[2], c[3], float(c[4]), float(c[5]), cls, code, state, c[11], int(c[14] or 0))
            (populated if is_p else admin if is_a else other).append(p)
    return populated, admin, other


def index(places, names):
    idx = collections.defaultdict(dict)
    for p in places:
        for n in names(p):
            k = place_key(n)
            if k:
                idx[(k, p.state)][p.gid] = p
    return idx


def primary_names(p):
    return (p.name, p.ascii)


def admin_names(p):
    return [ADMIN_AFFIX.sub("", n) for n in (p.name, p.ascii)]


def alternate_names(p):
    return p.alts.split(",") if p.alts else ()


def match_stations(pairs, populated, admin, other):
    tiers = [
        ("populated-place", index(populated, primary_names)),
        ("township/admin", index(admin, admin_names)),
        ("alternate-name", index(populated, alternate_names)),
        ("non-P feature", index(other, primary_names)),
    ]
    by_id = {p.gid: p for p in other + admin + populated}
    matched, unmatched = {}, []
    for pair in sorted(pairs):
        city, state = pair
        if pair in ALIASES:
            matched[pair] = ("manual-alias", by_id[ALIASES[pair]], 1)
            continue
        for tier, idx in tiers:
            cands = list(idx.get((place_key(city), state), {}).values())
            if not cands:
                continue
            method, pool = tier, cands
            if pair in STATION_COUNTY:
                pool = [p for p in cands if p.county == STATION_COUNTY[pair]]
                if not pool:
                    raise CommandError(f"override {pair} -> {STATION_COUNTY[pair]} matches nothing")
                method = tier + "+county-override"
            matched[pair] = (method, min(pool, key=rank), len(cands))
            break
        else:
            unmatched.append(pair)
    return matched, unmatched


# ---------------------------------------------------------------- user gazetteer
ALT_MIN_POP = 10_000


def build_gazetteer(populated, admin):
    """One row per (state, key). Priority: official name > township > alternate name."""
    best = {}  # (key, state) -> (priority, rank, label, place)

    def offer(label, place, priority):
        key = (place_key(label), place.state)
        if not key[0]:
            return
        entry = (priority, rank(place), label, place)
        if key not in best or entry[:2] < best[key][:2]:
            best[key] = entry

    by_id = {p.gid: p for p in populated}
    for (name, _), gid in USER_ALIASES.items():
        offer(name, by_id[gid], 0)
    for p in populated:
        offer(p.name, p, 1)
        offer(p.ascii, p, 1)
    for p in admin:
        for n in admin_names(p):
            offer(n, p, 2)
    for p in populated:
        if p.pop >= ALT_MIN_POP:
            for alt in alternate_names(p):
                # ASCII words only; drops other scripts, airport codes (ORD, LAX) and URLs.
                if re.fullmatch(r"[A-Z][A-Za-z .'\-]{3,40}", alt):
                    offer(alt, p, 3)
    return best


def write_gazetteer(best, path):
    buf = io.StringIO()
    for (_, state), (_, _, label, p) in sorted(best.items(), key=lambda kv: (kv[0][1], kv[1][0], -kv[1][3].pop, kv[0][0])):
        buf.write(f"{state}\t{label}\t{p.lat:.4f}\t{p.lon:.4f}\t{p.pop}\n")
    raw = buf.getvalue().encode("utf-8")
    with open(path, "wb") as fh, gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
        gz.write(raw)  # mtime=0 -> reproducible bytes in git
    return len(raw)


class Command(BaseCommand):
    help = "Rebuild the station coordinates and place gazetteer from GeoNames US.txt"

    def add_arguments(self, parser):
        parser.add_argument("geonames_txt", help="path to the unzipped GeoNames US.txt")

    def handle(self, *args, geonames_txt, **options):
        started = time.time()
        rows, pairs = read_stations(settings.FUEL_PRICES_CSV)
        wanted = {(place_key(city), state) for city, state in pairs}
        populated, admin, other = read_geonames(geonames_txt, wanted)
        matched, unmatched = match_stations(pairs, populated, admin, other)

        with open(settings.STATION_PLACES_CSV, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(
                ["city", "state", "lat", "lon", "geonameid", "geonames_name", "method", "candidates"]
            )
            for (city, state), (method, place, count) in sorted(
                matched.items(), key=lambda item: (item[0][1], item[0][0])
            ):
                writer.writerow(
                    [city, state, f"{place.lat:.5f}", f"{place.lon:.5f}", place.gid,
                     place.name, method, count]
                )

        write_gazetteer(build_gazetteer(populated, admin), settings.US_PLACES_GZ)
        self.stdout.write(f"matched {len(matched)} of {len(pairs)} towns")
        if unmatched:
            self.stderr.write(f"unmatched: {unmatched}")
        self.stdout.write(self.style.SUCCESS(f"done in {time.time() - started:.1f}s"))
