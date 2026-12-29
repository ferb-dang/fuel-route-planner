"""Errors the planner can raise. Each one knows its HTTP status."""


class TripError(Exception):
    status_code = 400
    code = "bad_request"


class LocationNotFound(TripError):
    code = "location_not_found"


class LocationOutsideUSA(TripError):
    code = "location_outside_usa"


class NoRouteFound(TripError):
    status_code = 422
    code = "no_route"


class RouteNotDrivable(TripError):
    status_code = 422
    code = "not_enough_fuel_stations"


class UpstreamError(TripError):
    status_code = 502
    code = "upstream_error"


class UpstreamBusy(UpstreamError):
    status_code = 503
    code = "upstream_rate_limited"


class UpstreamTimeout(UpstreamError):
    status_code = 504
    code = "upstream_timeout"
