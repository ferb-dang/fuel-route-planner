"""Fakes for the outside services, so tests never touch the network."""

from unittest import mock


def encode_polyline(points, precision=6):
    factor = 10**precision
    out, previous = [], (0, 0)
    for lat, lon in points:
        current = (round(lat * factor), round(lon * factor))
        for value in (current[0] - previous[0], current[1] - previous[1]):
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        previous = current
    return "".join(out)


def fake_response(status=200, body=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = body
    return response


def osrm_response(points, miles, hours=10.0):
    return fake_response(
        body={
            "code": "Ok",
            "waypoints": [{"distance": 5}, {"distance": 5}],
            "routes": [
                {
                    "distance": miles * 1609.344,
                    "duration": hours * 3600,
                    "geometry": encode_polyline(points),
                }
            ],
        }
    )


def straight_line(a, b, pieces=200):
    return [
        (a[0] + (b[0] - a[0]) * i / pieces, a[1] + (b[1] - a[1]) * i / pieces)
        for i in range(pieces + 1)
    ]
