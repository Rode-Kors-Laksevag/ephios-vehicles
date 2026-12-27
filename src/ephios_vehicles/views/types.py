from django.forms import modelform_factory
from django.utils.translation import gettext_lazy as _

from ephios.extra.mixins import StaffRequiredMixin
from ephios_vehicles._compat import TypeDeleteView, TypeListView, TypeUpdateView
from ephios_vehicles.forms import BookingTypeForm
from ephios_vehicles.models import BookingType, DriveType


class BookingTypeMixin(StaffRequiredMixin):
    model = BookingType
    table_id = "event_table"
    add_label = _("Add booking type")
    edit_label = _("Edit booking type")
    delete_question = _('Are you sure you want to delete the booking type "%(bookingtype)s"?')


class BookingTypeListView(BookingTypeMixin, TypeListView):
    pass


class BookingTypeUpdateView(BookingTypeMixin, TypeUpdateView):
    form_class = BookingTypeForm


class BookingTypeDeleteView(BookingTypeMixin, TypeDeleteView):
    pass


class DriveTypeMixin(StaffRequiredMixin):
    model = DriveType
    add_label = _("Add driving type")
    edit_label = _("Edit driving type")
    delete_question = _('Are you sure you want to delete the driving type "%(drivetype)s"?')


class DriveTypeListView(DriveTypeMixin, TypeListView):
    pass


class DriveTypeUpdateView(DriveTypeMixin, TypeUpdateView):
    form_class = modelform_factory(DriveType, fields=["name"], labels={"name": _("Title")})


class DriveTypeDeleteView(DriveTypeMixin, TypeDeleteView):
    pass
