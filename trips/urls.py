from django.urls import path

from . import views

app_name = "trips"

urlpatterns = [
    path("route/", views.RoutePlanView.as_view(), name="route"),
    path("route/map/", views.RouteMapView.as_view(), name="route-map"),
]
