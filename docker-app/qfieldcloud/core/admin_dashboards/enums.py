from datetime import timedelta

from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrOrPromise
from enum_properties import StrEnumProperties


class DashboardPeriod(StrEnumProperties):
    """The periods an admin can pick for the dashboard, each counted back from now.

    The value is used in the `period` parameter and in the cache keys of the cards.

    Attributes:
        label: the name shown in the period picker, e.g. "Last 30 days"
        duration: how far back from now the period goes
    """

    label: StrOrPromise
    duration: timedelta

    LAST_24_HOURS = "24h", _("Last 24 hours"), timedelta(hours=24)
    LAST_7_DAYS = "7d", _("Last 7 days"), timedelta(days=7)
    LAST_30_DAYS = "30d", _("Last 30 days"), timedelta(days=30)
    LAST_90_DAYS = "90d", _("Last 90 days"), timedelta(days=90)
    LAST_YEAR = "1y", _("Last year"), timedelta(days=365)


DEFAULT_DASHBOARD_PERIOD = DashboardPeriod.LAST_30_DAYS
