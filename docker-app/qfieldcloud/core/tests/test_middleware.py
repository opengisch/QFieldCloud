import logging

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APITransactionTestCase

from qfieldcloud.core.middleware.timezone import TimezoneMiddleware
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin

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
