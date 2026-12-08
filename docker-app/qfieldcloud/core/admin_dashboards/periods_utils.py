from datetime import datetime, timedelta
from typing import TypedDict

from django.http import QueryDict
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrOrPromise


class DashboardPeriod(TypedDict):
    """A period of the dashboard period picker.

    Attributes:
        title: the name shown in the period picker, e.g. "Last 30 days"
        duration: how far back from now the period goes
    """

    title: StrOrPromise
    duration: timedelta


# The periods an admin can pick for the dashboard, each counted back from now.
# The key is used in the `period` parameter and in the cache keys of the cards.
DASHBOARD_PERIODS: dict[str, DashboardPeriod] = {
    "24h": {"title": _("Last 24 hours"), "duration": timedelta(hours=24)},
    "7d": {"title": _("Last 7 days"), "duration": timedelta(days=7)},
    "30d": {"title": _("Last 30 days"), "duration": timedelta(days=30)},
    "90d": {"title": _("Last 90 days"), "duration": timedelta(days=90)},
    "1y": {"title": _("Last year"), "duration": timedelta(days=365)},
}
DEFAULT_DASHBOARD_PERIOD = "30d"


def get_period(query_dict: QueryDict) -> str:
    """Returns the period of the `period` parameter, such as `30d`, or the default period when it is missing or unknown."""
    period = query_dict.get("period", "")

    if period in DASHBOARD_PERIODS:
        return period

    return DEFAULT_DASHBOARD_PERIOD


def get_valid_period_str(period: str) -> str:
    """Returns a period string that is valid for the dashboard."""
    if period in DASHBOARD_PERIODS:
        return period

    return DEFAULT_DASHBOARD_PERIOD


def get_period_duration(period: str | None) -> timedelta:
    """Returns how far back from now the `period` goes.

    Raises:
        ValueError: when there is no `period`, but the card requires one to compute its stats.
    """
    if period is None:
        raise ValueError("This card needs a period to compute its stats.")

    return DASHBOARD_PERIODS[period]["duration"]


def get_period_start(period: str | None) -> datetime:
    """Returns when the `period` starts, counting back from now.

    Raises:
        ValueError: when there is no `period`, see `get_period_duration`.
    """
    return timezone.now() - get_period_duration(period)
