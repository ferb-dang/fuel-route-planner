from django.conf import settings
from rest_framework import serializers


class TripRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, help_text="'City, ST' or 'lat,lon'")
    finish = serializers.CharField(max_length=200, help_text="'City, ST' or 'lat,lon'")
    stop_penalty = serializers.FloatField(min_value=0, max_value=100, required=False)
    start_fuel_gallons = serializers.FloatField(min_value=0, required=False, default=0.0)
    include_geometry = serializers.BooleanField(required=False, default=True)

    def validate_start_fuel_gallons(self, value):
        tank = settings.VEHICLE_MAX_RANGE_MILES / settings.VEHICLE_MPG
        if value > tank:
            raise serializers.ValidationError(f"The tank only holds {tank:g} gallons.")
        return value

    def validate(self, attrs):
        attrs.setdefault("stop_penalty", settings.DEFAULT_STOP_PENALTY_USD)
        return attrs
