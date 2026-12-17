import logging
from datetime import UTC, datetime

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APITransactionTestCase

from qfieldcloud.core.middleware.timezone import TimezoneMiddleware
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.project.models import Project

logging.disable(logging.CRITICAL)


class QfcTestCase(QfcContentFixtureMixin, APITransactionTestCase):
    def setUp(self):
        super().setUp()

        self.factory = RequestFactory()

    def get_response(self, request):
        return None

    def test_activates_authenticated_users_saved_timezone(self):
        self.u1.useraccount.timezone = "Europe/Sofia"
        self.u1.useraccount.save()

        request = self.factory.get("/")
        request.user = self.u1

        TimezoneMiddleware(self.get_response)(request)

        self.assertEqual(str(timezone.get_current_timezone()), "Europe/Sofia")

    def test_falls_back_to_server_timezone_for_anonymous_user(self):
        request = self.factory.get("/")
        request.user = AnonymousUser()

        TimezoneMiddleware(self.get_response)(request)

        self.assertEqual(
            str(timezone.get_current_timezone()), str(timezone.get_default_timezone())
        )

    def test_uses_utc_for_api_requests(self):
        self.u1.useraccount.timezone = "Europe/Sofia"
        self.u1.useraccount.save()

        with self.subTest("Test an authenticated user's API request uses UTC"):
            request = self.factory.get("/api/v1/projects/")
            request.user = self.u1

            TimezoneMiddleware(self.get_response)(request)

            self.assertEqual(str(timezone.get_current_timezone()), "UTC")

        with self.subTest("Test an anonymous user's API request uses UTC"):
            request = self.factory.get("/api/v1/projects/")
            request.user = AnonymousUser()

            TimezoneMiddleware(self.get_response)(request)

            self.assertEqual(str(timezone.get_current_timezone()), "UTC")

    def test_api_returns_datetimes_in_utc_for_user_with_other_timezone(self):
        self.u1.useraccount.timezone = "Europe/Sofia"
        self.u1.useraccount.save()
        Project.objects.filter(pk=self.p1.pk).update(
            created_at=datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
        )
        self.client.force_login(self.u1)

        response = self.client.get(
            f"/api/v1/projects/{self.p1.pk}/", headers={"accept": "application/json"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["created_at"], "2026-01-15T10:00:00Z")
