"""Standalone compatibility helpers for pure stock ephios (>=0.27)."""

import sys
from math import sqrt
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.template.defaultfilters import filesizeformat
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import DeleteView, ListView, UpdateView
from django_select2.forms import Select2MultipleWidget

from ephios.core import signals as core_signals

MAX_FILE_SIZE = 30 * 1024 * 1024
HTML_TYPE_FORM = sys.intern("type_form")
DEFAULT_MAP_CENTER = (59.91, 10.75)
DEFAULT_MAP_TILES_URL = (
    "https://cache.kartverket.no/v1/wmts/1.0.0/sjokartraster/default/webmercator/{z}/{y}/{x}.png"
)


def choose_many(queryset, label, **kwargs):
    return forms.ModelMultipleChoiceField(
        queryset=queryset, required=False, label=label, widget=Select2MultipleWidget, **kwargs
    )


def foreign_key(to, on_delete, related_name=None, verbose_name=None, **options):
    """A nullable foreign key; its index is declared and named in Meta.indexes."""
    options = {"null": True, "blank": True, "db_index": False} | options
    return models.ForeignKey(
        to, on_delete, related_name=related_name, verbose_name=verbose_name, **options
    )


def indexes(prefix, *fields):
    """A named index on each of these foreign keys."""
    return [models.Index(fields=[field], name=f"{prefix}_{field}_idx") for field in fields]


def calculate_luminance(rgb: tuple):
    r, g, b = (
        (
            channel / 255 / 12.92
            if channel / 255 <= 0.03928
            else ((channel / 255 + 0.055) / 1.055) ** 2.4
        )
        for channel in rgb
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def get_text_color_for_background(background_luminance: float):
    return "#000000" if background_luminance > sqrt(1.05 * 0.05) - 0.05 else "#ffffff"


def get_text_color_for_hex(hex_color: str):
    return get_text_color_for_background(calculate_luminance(tuple(bytes.fromhex(hex_color[1:]))))


def get_dark_mode_background(hex_color: str):
    """Lift very dark badge colours (like default #343a40) so they separate from dark cards."""
    rgb = tuple(bytes.fromhex(hex_color[1:]))
    if calculate_luminance(rgb) >= 0.06:
        return None
    if max(rgb) - min(rgb) <= 20:
        return "var(--bs-border-color)"

    def tint(factor):
        return tuple(round(channel + (255 - channel) * factor) for channel in rgb)

    lo, hi = 0.0, 1.0
    for _ in range(16):
        mid = (lo + hi) / 2
        if calculate_luminance(tint(mid)) < 0.08:
            lo = mid
        else:
            hi = mid
    return f"#{bytes(tint(hi)).hex()}"


def validate_uploads(uploads):
    uploads = [upload for upload in uploads if upload]
    if not uploads:
        return
    if any(upload.size > MAX_FILE_SIZE for upload in uploads):
        raise ValidationError(
            _("Files can be up to %(limit)s."),
            params={"limit": filesizeformat(MAX_FILE_SIZE)},
        )
    quota_fn = getattr(settings, "GET_USERCONTENT_QUOTA", None)
    if callable(quota_fn):
        _used, free = quota_fn()
        if sum(upload.size for upload in uploads) > free:
            raise ValidationError(
                _("The file is too large. There are only %(quota)s available."),
                params={"quota": filesizeformat(free)},
            )


class SettingsTypeMixin:
    @property
    def urls(self):
        prefix = f"{self.model._meta.app_label}:{self.model._meta.model_name}"
        return {action: f"{prefix}_{action}" for action in ("list", "create", "edit", "delete")}

    def get_success_url(self):
        return reverse(self.urls["list"])


class TypeListView(SettingsTypeMixin, ListView):
    template_name = "vehicles/type_list.html"


class TypeUpdateView(SettingsTypeMixin, SuccessMessageMixin, UpdateView):
    template_name = "vehicles/type_form.html"

    def get_object(self, queryset=None):
        return super().get_object(queryset) if self.pk_url_kwarg in self.kwargs else None


class TypeDeleteView(SettingsTypeMixin, DeleteView):
    template_name = "vehicles/type_confirm_delete.html"

    def get_context_data(self, **kwargs):
        question = self.delete_question % {self.model._meta.model_name: self.object}
        return super().get_context_data(delete_question=question, **kwargs)

    def get_success_url(self):
        if message := getattr(self, "delete_message", ""):
            messages.info(self.request, message.format(type=self.object))
        return super().get_success_url()


def type_urls(list_view, update_view, delete_view):
    prefix = list_view.model._meta.model_name
    return [
        path("", list_view.as_view(), name=f"{prefix}_list"),
        path("create/", update_view.as_view(), name=f"{prefix}_create"),
        path("<int:pk>/", update_view.as_view(), name=f"{prefix}_edit"),
        path("<int:pk>/delete/", delete_view.as_view(), name=f"{prefix}_delete"),
    ]


def next_page_url(request, after, default=None, **context):
    """Delegate to core's next_page signal if installed, otherwise return default."""
    core_fn = getattr(core_signals, "next_page_url", None)
    if callable(core_fn):
        return core_fn(request, after, default=default, **context)
    next_page_signal = getattr(core_signals, "next_page", None)
    if next_page_signal is not None:
        for __, url in next_page_signal.send(
            sender=None, request=request, after=after, **context
        ):
            if url:
                return url
    return default


def default_map_center():
    center = getattr(settings, "VEHICLES_DEFAULT_MAP_CENTER", DEFAULT_MAP_CENTER)
    return float(center[0]), float(center[1])


def map_tiles_url():
    return getattr(settings, "VEHICLES_MAP_TILES_URL", DEFAULT_MAP_TILES_URL)


def map_tiles_origin():
    parsed = urlsplit(map_tiles_url())
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
