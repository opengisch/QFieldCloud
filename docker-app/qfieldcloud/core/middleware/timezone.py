import zoneinfo

from django.conf import settings
from django.utils import timezone

API_PATH_PREFIX = "/api/"


class TimezoneMiddleware:
    """Activates the time zone of the request.

    API requests use UTC. Other requests use the user's time zone, or `settings.TIME_ZONE` as a fallback.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith(API_PATH_PREFIX):
            user_tz = zoneinfo.ZoneInfo("UTC")
        elif request.user.is_authenticated and hasattr(request.user, "useraccount"):
            user_tz = request.user.useraccount.timezone

            assert user_tz, "UserAccount.timezone must not be empty"
        elif settings.TIME_ZONE:
            user_tz = zoneinfo.ZoneInfo(settings.TIME_ZONE)
        else:
            user_tz = None

        if user_tz:
            timezone.activate(user_tz)
        else:
            timezone.deactivate()

        return self.get_response(request)
