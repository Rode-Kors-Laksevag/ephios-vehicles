from django.urls import path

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
from ephios_vehicles.views.map import (
    GeozoneCreateView,
    GeozoneDeleteView,
    GeozoneUpdateView,
    MapPositionsView,
    MapProviderCreateView,
    MapProviderDeleteView,
    MapProviderUpdateView,
    MapSettingsView,
    MapView,
)
from ephios_vehicles.views.opendrift import OpenDriftResultView, OpenDriftView
from ephios_vehicles.views.planner import PlannerView, ShipsView
from ephios_vehicles.views.radio import RadioLogView
from ephios_vehicles.views.settings import (
    VehicleDeviationCategoryView,
    VehicleIntegrationCreateView,
    VehicleIntegrationDeleteView,
    VehicleIntegrationListView,
    VehicleIntegrationUpdateView,
    VehicleSettingsView,
)
from ephios_vehicles.views.types import (
    BookingTypeCreateView,
    BookingTypeDeleteView,
    BookingTypeListView,
    BookingTypeUpdateView,
    DriveTypeCreateView,
    DriveTypeDeleteView,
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
    path("map/", MapView.as_view(), name="map"),
    path("map/positions/", MapPositionsView.as_view(), name="map_positions"),
    path("map/settings/", MapSettingsView.as_view(), name="map_settings"),
    path(
        "map/settings/providers/create/",
        MapProviderCreateView.as_view(),
        name="mapprovider_create",
    ),
    path(
        "map/settings/providers/<int:pk>/",
        MapProviderUpdateView.as_view(),
        name="mapprovider_edit",
    ),
    path(
        "map/settings/providers/<int:pk>/delete/",
        MapProviderDeleteView.as_view(),
        name="mapprovider_delete",
    ),
    path(
        "map/settings/geozones/create/",
        GeozoneCreateView.as_view(),
        name="geozone_create",
    ),
    path(
        "map/settings/geozones/<int:pk>/",
        GeozoneUpdateView.as_view(),
        name="geozone_edit",
    ),
    path(
        "map/settings/geozones/<int:pk>/delete/",
        GeozoneDeleteView.as_view(),
        name="geozone_delete",
    ),
    path("vehicles/settings/", VehicleSettingsView.as_view(), name="settings"),
    path(
        "vehicles/settings/deviation-category/",
        VehicleDeviationCategoryView.as_view(),
        name="set_deviation_category",
    ),
    path(
        "vehicles/services/",
        VehicleIntegrationListView.as_view(),
        name="integration_list",
    ),
    path(
        "vehicles/services/create/",
        VehicleIntegrationCreateView.as_view(),
        name="integration_create",
    ),
    path(
        "vehicles/services/<int:pk>/",
        VehicleIntegrationUpdateView.as_view(),
        name="integration_edit",
    ),
    path(
        "vehicles/services/<int:pk>/delete/",
        VehicleIntegrationDeleteView.as_view(),
        name="integration_delete",
    ),
    path("vehicles/booking-types/", BookingTypeListView.as_view(), name="bookingtype_list"),
    path(
        "vehicles/booking-types/create/",
        BookingTypeCreateView.as_view(),
        name="bookingtype_create",
    ),
    path(
        "vehicles/booking-types/<int:pk>/",
        BookingTypeUpdateView.as_view(),
        name="bookingtype_edit",
    ),
    path(
        "vehicles/booking-types/<int:pk>/delete/",
        BookingTypeDeleteView.as_view(),
        name="bookingtype_delete",
    ),
    path(
        "vehicles/driving-types/create/",
        DriveTypeCreateView.as_view(),
        name="drivetype_create",
    ),
    path(
        "vehicles/driving-types/<int:pk>/",
        DriveTypeUpdateView.as_view(),
        name="drivetype_edit",
    ),
    path(
        "vehicles/driving-types/<int:pk>/delete/",
        DriveTypeDeleteView.as_view(),
        name="drivetype_delete",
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
