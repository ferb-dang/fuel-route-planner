"""Small geometry helpers. Points are (lat, lon) tuples, distances are miles."""

from math import asin, cos, radians, sin, sqrt

EARTH_RADIUS_MILES = 3958.8
MILES_PER_DEG_LAT = 69.05
MILES_PER_DEG_LON_EQUATOR = 69.17


def haversine_miles(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (a[0], a[1], b[0], b[1]))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * asin(sqrt(h))


def approx_miles(a, b):
    """Flat-earth distance: accurate enough below ~100 miles and much cheaper."""
    dy = (a[0] - b[0]) * MILES_PER_DEG_LAT
    dx = (a[1] - b[1]) * MILES_PER_DEG_LON_EQUATOR * cos(radians((a[0] + b[0]) / 2))
    return sqrt(dx * dx + dy * dy)


def decode_polyline(encoded, precision=6):
    """Decode a Google/OSRM encoded polyline into [(lat, lon), ...]."""
    factor = 10**precision
    points, index, lat, lon = [], 0, 0, 0
    length = len(encoded)
    while index < length:
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append((lat / factor, lon / factor))
    return points


def sample_route(points, total_miles, step=1.0):
    """Points spaced at most `step` miles apart, each with its mile marker.

    Markers are scaled so the last one equals the router's road distance.
    """
    if not points:
        return []
    lengths = [approx_miles(a, b) for a, b in zip(points, points[1:])]
    measured = sum(lengths)
    scale = total_miles / measured if measured else 0.0

    samples = [(points[0][0], points[0][1], 0.0)]
    travelled, last_kept = 0.0, 0.0
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        pieces = int(length // step) + 1
        for k in range(1, pieces + 1):
            mile = travelled + length * k / pieces
            if mile - last_kept >= step / 2:
                t = k / pieces
                samples.append(
                    (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, mile * scale)
                )
                last_kept = mile
        travelled += length
    if len(samples) > 1 and total_miles - samples[-1][2] < 1e-6:
        samples.pop()  # the end point is already there
    samples.append((points[-1][0], points[-1][1], total_miles))
    return samples


def simplify(points, tolerance_miles=0.1):
    """Douglas-Peucker line simplification, so responses stay small."""
    if len(points) < 3:
        return list(points)
    mid_lat = (points[0][0] + points[-1][0]) / 2
    kx = MILES_PER_DEG_LON_EQUATOR * cos(radians(mid_lat))
    xy = [(lon * kx, lat * MILES_PER_DEG_LAT) for lat, lon in points]

    keep = bytearray(len(points))
    keep[0] = keep[-1] = 1
    limit = tolerance_miles**2
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        ax, ay = xy[first]
        dx, dy = xy[last][0] - ax, xy[last][1] - ay
        length2 = dx * dx + dy * dy
        worst, index = limit, 0
        for i in range(first + 1, last):
            px, py = xy[i][0] - ax, xy[i][1] - ay
            if length2:
                t = (px * dx + py * dy) / length2
                if t > 1:
                    px, py = px - dx, py - dy
                elif t > 0:
                    px, py = px - t * dx, py - t * dy
            distance2 = px * px + py * py
            if distance2 > worst:
                worst, index = distance2, i
        if index:
            keep[index] = 1
            stack.append((first, index))
            stack.append((index, last))
    return [p for p, k in zip(points, keep) if k]
