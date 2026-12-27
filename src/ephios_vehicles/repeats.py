"""Repeat schedules: django-recurrence rules, read, checked and shown the same way everywhere.

A schedule is read from its first occurrence in local time, so a weekly booking keeps its clock
time across daylight saving time. The forms offer daily, weekly, monthly and yearly rules. Each of
those repeats itself exactly after a whole number of 400-year Gregorian cycles, the length after
which the calendar's weekdays, month lengths and leap days come round again; that is what lets a
check reach the end of an endless schedule.
"""

from datetime import datetime, time, timedelta
from math import lcm

import recurrence
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.dates import MONTHS, WEEKDAYS
from django.utils.formats import date_format
from django.utils.text import capfirst, get_text_list
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _
from recurrence.exceptions import DeserializationError
from recurrence.forms import RecurrenceField

from ephios.extra.widgets import RecurrenceWidget
from ephios.modellogging.recorders import ModelFieldLogRecorder

# Days in 400 Gregorian years.
CYCLE_DAYS = 146097
# Steps per frequency in one Gregorian cycle.
STEPS_PER_CYCLE = {
    recurrence.YEARLY: 400,
    recurrence.MONTHLY: 4800,
    recurrence.WEEKLY: 20871,
    recurrence.DAILY: CYCLE_DAYS,
}
FREQUENCIES = tuple(STEPS_PER_CYCLE)
# Require an end date when occurrence-by-occurrence evaluation exceeds this limit.
MAX_OCCURRENCES = 200_000

TOO_LONG = _(
    "This schedule has too many occurrences to check. Choose a repeat end or fewer repeats."
)


def is_bounded(rule):
    return bool(rule.until or rule.count)


def series(repeats, first):
    """The schedule's dateutil rule set from first, to the second as rules count time."""
    return repeats.to_dateutil_rruleset(dtstart=first.replace(microsecond=0))


def occurrences(repeats, first, after, before, limit=None):
    """The starts from after to before, both included, of a schedule that begins at first.

    First is the schedule's own start as an aware datetime in its local time zone; it is always an
    occurrence. With a limit, more occurrences than that is a ValidationError.
    """
    if not repeats:
        return [first] if after <= first <= before else []
    found = []
    for moment in series(repeats, first).xafter(after, inc=True):
        if moment > before:
            break
        found.append(moment)
        if limit is not None and len(found) > limit:
            raise ValidationError(TOO_LONG)
    return found


def next_after(repeats, first, moment):
    """The first start after moment, or None when the schedule has ended or does not repeat."""
    if not repeats:
        return None
    return series(repeats, first).after(moment)


def last_start(repeats, first):
    """The schedule's last start, or None when it repeats without end."""
    if not repeats:
        return first
    if any(not is_bounded(rule) for rule in repeats.rrules):
        return None
    last = first
    for count, moment in enumerate(series(repeats, first)):
        if count > MAX_OCCURRENCES:
            raise ValidationError(TOO_LONG)
        last = moment
    return last


def settles(repeats, first):
    """The moment from which only the schedule's endless rules are left.

    After it, the schedule repeats itself every cycles() 400-year cycles.
    """
    moments = [first, *repeats.rdates, *repeats.exdates]
    for rule in [*repeats.rrules, *repeats.exrules]:
        if rule.until:
            moments.append(rule.until)
        elif rule.count:
            if rule.count > MAX_OCCURRENCES:
                raise ValidationError(TOO_LONG)
            moments.extend(rule.to_dateutil_rrule(dtstart=first.replace(microsecond=0))[-1:])
    return max(moments)


def cycles(repeats):
    """The number of 400-year cycles after which the schedule's endless rules repeat themselves.

    A rule every n steps comes back to the same calendar position after the least common multiple
    of n and the steps in one cycle. A schedule with no endless rule needs one cycle at most.
    """
    count = 1
    for rule in [*repeats.rrules, *repeats.exrules]:
        if is_bounded(rule):
            continue
        steps = STEPS_PER_CYCLE.get(rule.freq)
        if steps is None:
            raise ValidationError(gettext("Choose a repeat end for this schedule."))
        count = lcm(count, lcm(rule.interval or 1, steps) // steps)
    return count


def cycle_length(count):
    return timedelta(days=CYCLE_DAYS * count)


# Form fields


def fit(repeats, first):
    """The schedule as it is saved, for a series that begins at first (aware, local).

    The picker gives dates at midnight. A rule then runs to the end of its last day, and a date
    added or left out falls at the time of day the series starts, which is when its occurrence
    starts. Dates or exclusions without a rule or a date to repeat on are dropped.
    """
    if not repeats or not (repeats.rrules or repeats.rdates):
        return recurrence.Recurrence()
    zone = first.tzinfo

    def on_day(moment, clock):
        return datetime.combine(moment.astimezone(zone).date(), clock, tzinfo=zone)

    for rule in [*repeats.rrules, *repeats.exrules]:
        if rule.until:
            rule.until = on_day(rule.until, time(23, 59, 59))
            if rule.until < first:
                raise ValidationError(gettext("The end date must not be before the start date."))
        if rule.count and rule.count > MAX_OCCURRENCES:
            raise ValidationError(TOO_LONG)
    starts_at = first.time()
    repeats.rdates = sorted({on_day(moment, starts_at) for moment in repeats.rdates})
    repeats.exdates = sorted({on_day(moment, starts_at) for moment in repeats.exdates})
    repeats.dtstart = repeats.dtend = None
    return repeats


class RepeatsWidget(RecurrenceWidget):
    """Self-contained repeat picker starting on the form's start date."""

    template_name = "vehicles/widgets/recurrence_picker.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["start_input"] = "id_start_date"
        return context


class RepeatsField(RecurrenceField):
    """A repeat schedule picked with stock ephios's picker; empty when nothing repeats."""

    widget = RepeatsWidget

    def __init__(self, **kwargs):
        kwargs.setdefault("label", _("Repeats"))
        super().__init__(
            frequencies=FREQUENCIES,
            accept_dtstart=False,
            accept_dtend=False,
            required=False,
            **kwargs,
        )
        self.error_messages["invalid_frequency"] = _(
            "Choose a schedule that repeats daily, weekly, monthly or yearly."
        )

    def clean(self, value):
        try:
            recurrence.deserialize(value or "")
        except DeserializationError:
            raise ValidationError(
                gettext("The repeat schedule could not be read."), code="invalid"
            ) from None
        return super().clean(value) or recurrence.Recurrence()

    def has_changed(self, initial, data):
        try:
            return str(recurrence.deserialize(data or "")) != str(initial or "")
        except DeserializationError:
            return True


# Schedule descriptions

POSITIONS = {
    1: _("the first %(weekday)s"),
    2: _("the second %(weekday)s"),
    3: _("the third %(weekday)s"),
    4: _("the fourth %(weekday)s"),
    5: _("the fifth %(weekday)s"),
    -1: _("the last %(weekday)s"),
    -2: _("the second last %(weekday)s"),
    -3: _("the third last %(weekday)s"),
    -4: _("the fourth last %(weekday)s"),
}
LAST_DAYS = {
    -1: _("the last day"),
    -2: _("the second last day"),
    -3: _("the third last day"),
    -4: _("the fourth last day"),
}


def every(rule):
    count = rule.interval or 1
    texts = {
        recurrence.YEARLY: ngettext("every year", "every %(count)s years", count),
        recurrence.MONTHLY: ngettext("every month", "every %(count)s months", count),
        recurrence.WEEKLY: ngettext("every week", "every %(count)s weeks", count),
        recurrence.DAILY: ngettext("every day", "every %(count)s days", count),
    }
    return texts.get(rule.freq, gettext("repeats")) % {"count": count}


def listed(items):
    return get_text_list([str(item) for item in items], gettext("and"))


def short_date(moment):
    return date_format(timezone.localtime(moment).date(), "SHORT_DATE_FORMAT")


def weekdays(rule):
    days = [recurrence.to_weekday(day) for day in rule.byday]
    positions = rule.bysetpos or [None]
    return [
        (POSITIONS.get(day.index or position) or "%(weekday)s") % {"weekday": WEEKDAYS[day.number]}
        for position in positions
        for day in days
    ]


def month_days(rule):
    days = list(rule.bymonthday)
    if rule.bysetpos == [-1] and len(days) > 1 and days == list(range(28, max(days) + 1)):
        return [gettext("day %(day)s, or the last day of shorter months") % {"day": max(days)}]
    items = []
    if numbers := [day for day in days if day > 0]:
        items.append(gettext("day %(days)s") % {"days": listed(numbers)})
    items += [LAST_DAYS.get(day, str(day)) for day in days if day < 0]
    return items


def describe_rule(rule):
    parts = [every(rule)]
    if rule.bymonth:
        parts.append(gettext("in %(months)s") % {"months": listed(MONTHS[m] for m in rule.bymonth)})
    on = month_days(rule) if rule.bymonthday else weekdays(rule) if rule.byday else []
    if on:
        parts.append(gettext("on %(days)s") % {"days": listed(on)})
    text = " ".join(parts)
    if rule.count:
        text += ", " + ngettext("%(count)s time", "%(count)s times", rule.count) % {
            "count": rule.count
        }
    elif rule.until:
        text += ", " + gettext("until %(date)s") % {"date": short_date(rule.until)}
    return text


def describe(repeats):
    """The schedule in words, such as "Every week on Monday, until 31.12.2026"; empty if none."""
    if not repeats:
        return ""
    parts = [describe_rule(rule) for rule in repeats.rrules]
    parts += [
        gettext("except %(rule)s") % {"rule": describe_rule(rule)} for rule in repeats.exrules
    ]
    if repeats.rdates:
        parts.append(gettext("also %(dates)s") % {"dates": listed(map(short_date, repeats.rdates))})
    if repeats.exdates:
        parts.append(
            gettext("except %(dates)s") % {"dates": listed(map(short_date, repeats.exdates))}
        )
    return capfirst("; ".join(parts))


def describe_text(value):
    """describe() for a schedule given as stored text, as a form's snapshot holds it."""
    try:
        return describe(recurrence.deserialize(value or ""))
    except DeserializationError:
        return ""


class RepeatsLogRecorder(ModelFieldLogRecorder):
    """Logs a schedule in words, as the pages show it, rather than as rules."""

    def attached(self, instance):
        self.old_value = describe(self.field.value_from_object(instance))

    def record(self, action, instance):
        self.new_value = describe(self.field.value_from_object(instance))
