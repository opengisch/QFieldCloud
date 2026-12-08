from django import template
from django.utils import formats
from django.utils.html import avoid_wrapping
from django.utils.safestring import SafeString
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from qfieldcloud.core.admin_dashboards.base import DashboardEntry
from qfieldcloud.core.admin_dashboards.periods_utils import get_valid_period_str

register = template.Library()


@register.filter(is_safe=True)
def filesizeformat10(bytes_) -> str:
    """Format the value like a 'human-readable' file size (i.e. 13 KB, 4.1 MB, 102 bytes, etc.).

    Unlike Django's `filesizeformat` which uses powers of 2 (e.g. 1024KB==1MB), `filesizeformat10` uses powers of 10 (e.g. 1000KB==1MB)
    """
    try:
        bytes_ = int(bytes_)
    except (TypeError, ValueError, UnicodeDecodeError):
        value = ngettext("%(size)d byte", "%(size)d bytes", 0) % {"size": 0}
        return avoid_wrapping(value)

    def filesize_number_format(value):
        return formats.number_format(round(value, 1), 1)

    KB = 10**3  # noqa: N806
    MB = 10**6  # noqa: N806
    GB = 10**9  # noqa: N806
    TB = 10**12  # noqa: N806
    PB = 10**15  # noqa: N806

    negative = bytes_ < 0
    if negative:
        bytes_ = -bytes_  # Allow formatting of negative numbers.

    if bytes_ < KB:
        value = ngettext("%(size)d byte", "%(size)d bytes", bytes_) % {"size": bytes_}
    elif bytes_ < MB:
        value = _("%s KB") % filesize_number_format(bytes_ / KB)
    elif bytes_ < GB:
        value = _("%s MB") % filesize_number_format(bytes_ / MB)
    elif bytes_ < TB:
        value = _("%s GB") % filesize_number_format(bytes_ / GB)
    elif bytes_ < PB:
        value = _("%s TB") % filesize_number_format(bytes_ / TB)
    else:
        value = _("%s PB") % filesize_number_format(bytes_ / PB)

    if negative:
        value = "-{}".format(value)

    return avoid_wrapping(value)


@register.filter()
def smooth_timedelta(timedeltaobj):
    """Convert a datetime.timedelta object into Days, Hours, Minutes, Seconds.

    Inspired by: https://stackoverflow.com/a/46928226/1226137
    """
    secs = timedeltaobj.total_seconds()
    time_str = ""
    if secs > 86400:  # 60sec * 60min * 24hrs
        days = secs // 86400
        time_str += _("{} days").format(int(days))
        secs = secs - days * 86400

    if secs > 3600:
        hrs = secs // 3600
        time_str += _(" {} hours").format(int(hrs))
        secs = secs - hrs * 3600

    if secs > 60:
        mins = secs // 60
        time_str += _(" {} minutes").format(int(mins))
        secs = secs - mins * 60

    if secs > 0:
        time_str += _(" {} seconds").format(int(secs))

    return time_str


@register.simple_tag
def render_dashboard_entry(dashboard_entry: DashboardEntry, period: str) -> SafeString:
    card = dashboard_entry.card()
    period = get_valid_period_str(period)

    return card.render(period)
