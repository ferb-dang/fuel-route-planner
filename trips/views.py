import logging
from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from django.views import View
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import TripRequestSerializer
from .services.errors import TripError
from .services.planner import plan_trip

PLAN_FIELDS = ("start", "finish", "stop_penalty", "start_fuel_gallons")

logger = logging.getLogger(__name__)


def _plan(params):
    return plan_trip(
        params["start"],
        params["finish"],
        stop_penalty=params["stop_penalty"],
        start_fuel_gallons=params["start_fuel_gallons"],
    )


def _log_upstream(exc):
    if exc.status_code >= 500:
        logger.warning("%s", exc, exc_info=exc)


class RoutePlanView(APIView):
    """GET or POST a start and finish in the USA, get the route and fuel stops."""

    def get(self, request):
        return self._respond(request, request.query_params)

    def post(self, request):
        return self._respond(request, request.data)

    def _respond(self, request, data):
        serializer = TripRequestSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        params = serializer.validated_data
        try:
            result = _plan(params)
        except TripError as exc:
            _log_upstream(exc)
            error = {"code": exc.code, "message": str(exc)}
            return Response({"error": error}, status=exc.status_code)

        query = urlencode({field: params[field] for field in PLAN_FIELDS})
        result["map_url"] = request.build_absolute_uri(f"{reverse('trips:route-map')}?{query}")
        if not params["include_geometry"]:
            del result["route"]
        return Response(result)


class RouteMapView(View):
    """The same plan drawn on a map. Reuses the cached route: no extra API call."""

    def get(self, request):
        serializer = TripRequestSerializer(data=request.GET)
        if not serializer.is_valid():
            errors = serializer.errors.items()
            context = {"error": " ".join(f"{field}: {found[0]}" for field, found in errors)}
            return render(request, "trips/map.html", context, status=400)
        try:
            trip = _plan(serializer.validated_data)
        except TripError as exc:
            _log_upstream(exc)
            context = {"error": str(exc)}
            return render(request, "trips/map.html", context, status=exc.status_code)
        return render(request, "trips/map.html", {"trip": trip})
