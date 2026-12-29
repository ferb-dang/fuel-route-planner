"""Load data files into memory ahead of the first request."""

from .places import load_places
from .stations import load_stations


def warm_up():
    load_places()
    load_stations()
