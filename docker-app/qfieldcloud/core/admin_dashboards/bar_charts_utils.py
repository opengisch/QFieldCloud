from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any, Literal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Count, QuerySet
from django.db.models.functions import Trunc
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext

# What one bar of a bar chart covers.
BarKind = Literal["hour", "day", "week"]

BAR_LENGTHS: dict[BarKind, timedelta] = {
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(weeks=1),
}

# A period up to this long gets a bar per hour, a longer one up to `DAILY_BARS_MAX_DURATION` a bar per calendar day, and a longer one a bar per week.
HOURLY_BARS_MAX_DURATION = timedelta(days=1)
DAILY_BARS_MAX_DURATION = timedelta(days=90)


def get_bar_kind(duration: timedelta) -> BarKind:
    """Returns whether each bar of the chart is an hour, a day or a week."""
    if duration <= HOURLY_BARS_MAX_DURATION:
        return "hour"

    if duration <= DAILY_BARS_MAX_DURATION:
        return "day"

    return "week"


def get_bar_timezone(bar_kind: BarKind) -> tzinfo:
    """Returns the time zone the bars are counted in.

    Hours use UTC. Days and weeks use the server's `TIME_ZONE`, so all admins share the same cached days, whatever their own time zone.
    """
    if bar_kind == "hour":
        return UTC

    return ZoneInfo(settings.TIME_ZONE)


def get_current_bar_position(bar_kind: BarKind) -> datetime:
    """Returns the start of the current bar for the current hour, calendar day, or week (starting on Monday)."""
    now = timezone.now().astimezone(get_bar_timezone(bar_kind))

    if bar_kind == "hour":
        return now.replace(minute=0, second=0, microsecond=0)

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if bar_kind == "week":
        return today - timedelta(days=today.weekday())

    return today


def get_bar_positions(duration: timedelta) -> list[datetime]:
    """Returns the start of each bar of a period, oldest first."""
    bar_kind = get_bar_kind(duration)
    current_bar = get_current_bar_position(bar_kind)
    bar_length = BAR_LENGTHS[bar_kind]

    bars = []
    for bars_ago in range(round(duration / bar_length) - 1, -1, -1):
        bars.append(current_bar - bars_ago * bar_length)

    return bars


def get_bar_heights(
    queryset: QuerySet[Any], bars: list[datetime], bar_kind: BarKind, date_field: str
) -> list[int]:
    """Returns how many `queryset` rows fall in each bar by their `date_field`, one number per bar in the order of `bars`, 0 for an empty bar."""
    rows = (
        queryset.filter(**{f"{date_field}__gte": bars[0]})
        .annotate(bar=Trunc(date_field, bar_kind, tzinfo=get_bar_timezone(bar_kind)))
        .order_by()
        .values("bar")
        .annotate(count=Count("pk"))
    )

    count_by_bar: dict[datetime, int] = {}
    for row in rows:
        count_by_bar[row["bar"]] = row["count"]

    counts = []
    for bar in bars:
        counts.append(count_by_bar.get(bar, 0))

    return counts


def get_bar_labels(bars: list[datetime], bar_kind: BarKind) -> list[str]:
    """Returns the x-axis labels of the `bars`, a week is labelled with its first and last day, e.g. "Nov 16 – Nov 22".

    The current bar is labelled "This hour", "Today" or "This week", as it is not over yet.
    """
    current_bar = get_current_bar_position(bar_kind)
    current_label = gettext("Today")
    label_format = "M j"
    label_timezone = get_bar_timezone(bar_kind)
    if bar_kind == "hour":
        current_label = gettext("This hour")
        label_format = "H:i"
        label_timezone = timezone.get_current_timezone()
    elif bar_kind == "week":
        current_label = gettext("This week")

    labels = []
    for bar in bars:
        if bar == current_bar:
            labels.append(current_label)
            continue

        label = date_format(timezone.localtime(bar, label_timezone), label_format)

        if bar_kind == "week":
            last_day = timezone.localtime(bar, label_timezone) + timedelta(days=6)
            label = f"{label} – {date_format(last_day, label_format)}"

        labels.append(label)

    return labels
