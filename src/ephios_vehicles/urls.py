from django.urls import include, path

from ephios_vehicles._compat import type_urls
from ephios_vehicles.views.boat import (
    BoatView,
    CrewView,
    EndView,
    EngineView,
    FindView,
    StartView,
    TypeView,
)
from ephios_vehicles.views.boatlog import BoatDriveView, BoatLogCreateView, BoatLogListView
from ephios_vehicles.views.booking import (
    BookingCreateView,
    BookingDeleteView,
    BookingDetailView,
    BookingUpdateView,
)
from ephios_vehicles.views.drive import (
    BookingSwitchDriverView,
    DriveEndView,
    DriveStartView,
)
from ephios_vehicles.views.opendrift import OpenDriftResultView, OpenDriftView
from ephios_vehicles.views.planner import PlannerView, ShipsView
from ephios_vehicles.views.radio import RadioLogView
from ephios_vehicles.views.types import (
    BookingTypeDeleteView,
    BookingTypeListView,
    BookingTypeUpdateView,
    DriveTypeDeleteView,
    DriveTypeListView,
    DriveTypeUpdateView,
)
from ephios_vehicles.views.vehicle import (
    VehicleCreateView,
    VehicleDeleteView,
    VehicleDetailView,
    VehicleListView,
    VehiclePhotoView,
    VehicleUpdateView,
)
from ephios_vehicles.views.vehiclelog import TripView, VehicleLogListView

app_name = "vehicles"
urlpatterns = [
    path("vehicles/", VehicleListView.as_view(), name="vehicle_list"),
    path("vehicles/create/", VehicleCreateView.as_view(), name="vehicle_create"),
    path("vehicles/<int:pk>/", VehicleDetailView.as_view(), name="vehicle_detail"),
    path("vehicles/<int:pk>/edit/", VehicleUpdateView.as_view(), name="vehicle_edit"),
    path("vehicles/<int:pk>/delete/", VehicleDeleteView.as_view(), name="vehicle_delete"),
    path("vehicles/<int:pk>/photo/", VehiclePhotoView.as_view(), name="vehicle_photo"),
    path("vehicles/<int:pk>/log/", VehicleLogListView.as_view(), name="vehiclelog_list"),
    path("vehicles/trip/<str:token>/", TripView.as_view(), name="trip"),
    path(
        "vehicles/booking-types/",
        include(type_urls(BookingTypeListView, BookingTypeUpdateView, BookingTypeDeleteView)),
    ),
    path(
        "vehicles/driving-types/",
        include(type_urls(DriveTypeListView, DriveTypeUpdateView, DriveTypeDeleteView)),
    ),
    path("vehicles/driving/start/", DriveStartView.as_view(), name="drive_start"),
    path("vehicles/driving/end/", DriveEndView.as_view(), name="drive_end"),
    path(
        "vehicles/bookings/<int:pk>/switch-driver/",
        BookingSwitchDriverView.as_view(),
        name="booking_switch_driver",
    ),
    path("vehicles/entries/create/", BookingCreateView.as_view(), name="booking_create"),
    path("vehicles/entries/<int:pk>/", BookingDetailView.as_view(), name="booking_detail"),
    path("vehicles/entries/<int:pk>/edit/", BookingUpdateView.as_view(), name="booking_edit"),
    path(
        "vehicles/entries/<int:pk>/delete/",
        BookingDeleteView.as_view(),
        name="booking_delete",
    ),
    path("boat/<int:pk>/", BoatView.as_view(), name="boat"),
    path("boat/<int:pk>/type/", TypeView.as_view(), name="boat_type"),
    path("boat/<int:pk>/crew/", CrewView.as_view(), name="boat_crew"),
    path("boat/<int:pk>/start/", StartView.as_view(), name="boat_start"),
    path("boat/<int:pk>/end/", EndView.as_view(), name="boat_end"),
    path("boat/<int:pk>/engine/", EngineView.as_view(), name="boat_engine"),
    path("boat/<int:pk>/find/", FindView.as_view(), name="boat_find"),
    path("boat/<int:pk>/radio/", RadioLogView.as_view(), name="boat_radio_log"),
    path("boat/<int:pk>/planner/", PlannerView.as_view(), name="boat_planner"),
    path("boat/<int:pk>/opendrift/", OpenDriftView.as_view(), name="boat_opendrift"),
    path(
        "boat/opendrift/<str:key>/",
        OpenDriftResultView.as_view(),
        name="boat_opendrift_result",
    ),
    path("boat/ships/", ShipsView.as_view(), name="boat_ships"),
    path("boat/<int:pk>/log/", BoatLogListView.as_view(), name="boat_logentry_list"),
    path("boat/<int:pk>/log/new/", BoatLogCreateView.as_view(), name="boat_logentry_create"),
    path("boat/<int:pk>/log/<int:drive>/", BoatDriveView.as_view(), name="boat_drive"),
]
