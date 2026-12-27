from datetime import date

from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from ephios.core.models import Notification
from ephios.core.services.notifications.types import AbstractNotificationHandler
from ephios.core.templatetags.settings_extras import make_absolute
from ephios.extra.permissions import ObjectSupportingModelBackend
from ephios_vehicles.models import Booking


class VehicleInspectionNotification(AbstractNotificationHandler):
    slug = "vehicles_inspection"
    title = _("A vehicle requires EU-kontroll")
    permission = "vehicles.change_booking"

    @classmethod
    def is_obsolete(cls, notification):
        inspection = Booking.inspection_for(notification.data["vehicle"])
        return (
            inspection is None
            or not inspection.may_change(notification.user)
            or timezone.localdate(inspection.starts_at) > timezone.localdate()
        )

    @classmethod
    def send(cls, vehicle, deadline, **additional_data):
        if Notification.objects.filter(
            slug=cls.slug, data__vehicle=vehicle.pk, data__deadline=deadline.isoformat()
        ).exists():
            return
        data = {
            "vehicle": vehicle.pk,
            "vehicle_name": vehicle.name,
            "deadline": deadline,
            **additional_data,
        }
        Notification.objects.bulk_create(
            Notification(slug=cls.slug, user=user, data=data)
            for user in ObjectSupportingModelBackend().with_perm(cls.permission)
        )

    @classmethod
    def get_subject(cls, notification):
        return _("{vehicle} requires EU-kontroll").format(vehicle=notification.data["vehicle_name"])

    @classmethod
    def get_body(cls, notification):
        return _("{vehicle} is due for EU-kontroll.").format(
            vehicle=notification.data["vehicle_name"]
        )

    @classmethod
    def get_lead(cls, notification):
        return ""

    @classmethod
    def get_rows(cls, notification):
        deadline = date.fromisoformat(str(notification.data["deadline"]))
        return [
            (_("Vehicle"), notification.data["vehicle_name"]),
            (_("Inspection"), "EU-kontroll"),
            (_("Inspection deadline"), f"{deadline:%d.%m.%Y}"),
        ]

    @classmethod
    def get_actions(cls, notification):
        inspection = Booking.inspection_for(notification.data["vehicle"])
        if (
            inspection is None
            or not Booking.objects.viewable_by(notification.user).filter(pk=inspection.pk).exists()
        ):
            return []
        return [
            (
                str(_("Edit booking")),
                make_absolute(inspection.get_absolute_url()),
            )
        ]
