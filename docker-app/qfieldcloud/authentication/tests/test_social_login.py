import logging
from unittest.mock import MagicMock

from allauth.account import app_settings
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialLogin
from allauth.socialaccount.providers.dummy.provider import DummyProvider
from django.test import TestCase, override_settings

from qfieldcloud.core.adapters import SocialAccountAdapter
from qfieldcloud.core.models import User
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin

logging.disable(logging.CRITICAL)


class QfcTestCase(QfcContentFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()

        self.dummy_provider = DummyProvider(request=MagicMock(), app=None)

    @override_settings(
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}}
    )
    def test_3rd_party_auth_does_not_link_to_organization(self):
        self.o1.email = "the_email@qfield.cloud"
        self.o1.save(update_fields=["email"])

        email_address = EmailAddress(email="the_email@qfield.cloud")
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNone(match_result)

    @override_settings(
        ACCOUNT_EMAIL_VERIFICATION=app_settings.EmailVerificationMethod.MANDATORY,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}},
    )
    def test_3rd_party_auth_does_not_link_to_unverified_email_when_verification_mandatory(
        self,
    ):
        self.u1.email = "the_email@qfield.cloud"
        self.u1.save(update_fields=["email"])

        email_address = EmailAddress(email="the_email@qfield.cloud")
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNone(match_result)

    @override_settings(
        ACCOUNT_EMAIL_VERIFICATION=app_settings.EmailVerificationMethod.OPTIONAL,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}},
    )
    def test_3rd_party_auth_links_to_user_with_unverified_email_when_verification_optional(
        self,
    ):
        self.u1.email = "the_email@qfield.cloud"
        self.u1.save(update_fields=["email"])

        email_address = EmailAddress(
            email="the_email@qfield.cloud",
            verified=True,
        )
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNotNone(match_result)

        matched_user, matched_email = match_result

        self.assertEqual(matched_user.pk, self.u1.pk)
        self.assertEqual(matched_email, "the_email@qfield.cloud")
        self.assertEqual(matched_user.email, "the_email@qfield.cloud")

    @override_settings(
        ACCOUNT_EMAIL_VERIFICATION=app_settings.EmailVerificationMethod.MANDATORY,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}},
    )
    def test_3rd_party_auth_links_to_user_and_not_organization(self):
        # an organization and a person user share the same email address.
        # note that the Organization is created first.
        self.o1.email = "shared@qfield.cloud"
        self.o1.save(update_fields=["email"])

        self.u1.email = "shared@qfield.cloud"
        self.u1.save(update_fields=["email"])

        EmailAddress.objects.create(
            user=self.u1,
            email="shared@qfield.cloud",
            verified=True,
            primary=True,
        )

        email_address = EmailAddress(
            email="shared@qfield.cloud",
            verified=True,
        )
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNotNone(match_result)

        matched_user, matched_email = match_result

        # social account must be linked to the person user, not the organization.
        self.assertEqual(matched_user.type, User.Type.PERSON)
        self.assertEqual(matched_user.pk, self.u1.pk)
        self.assertNotEqual(matched_user.pk, self.o1.pk)
        self.assertEqual(matched_email, "shared@qfield.cloud")
        self.assertEqual(matched_user.email, "shared@qfield.cloud")

    @override_settings(
        SOCIALACCOUNT_EMAIL_AUTHENTICATION=False,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": False}},
    )
    def test_3rd_party_auth_does_not_link_when_not_allowed(self):
        self.u1.email = "the_email@qfield.cloud"
        self.u1.save(update_fields=["email"])

        EmailAddress.objects.create(
            user=self.u1,
            email="the_email@qfield.cloud",
            verified=True,
            primary=True,
        )

        email_address = EmailAddress(email="the_email@qfield.cloud")
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNone(match_result)

    @override_settings(
        ACCOUNT_EMAIL_VERIFICATION=app_settings.EmailVerificationMethod.MANDATORY,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}},
    )
    def test_3rd_party_auth_links_mail_case_insensitive(self):
        self.u1.email = "The_Email@qfield.cloud"
        self.u1.save(update_fields=["email"])

        EmailAddress.objects.create(
            user=self.u1,
            email="The_Email@qfield.cloud",
            verified=True,
            primary=True,
        )

        email_address = EmailAddress(
            email="the_email@qfield.cloud",
            verified=True,
        )
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNotNone(match_result)

        matched_user, matched_email = match_result

        self.assertEqual(matched_user.pk, self.u1.pk)
        self.assertEqual(matched_email, "The_Email@qfield.cloud")
        self.assertEqual(matched_user.email, "The_Email@qfield.cloud")

    @override_settings(
        ACCOUNT_EMAIL_VERIFICATION=app_settings.EmailVerificationMethod.MANDATORY,
        SOCIALACCOUNT_PROVIDERS={"dummy": {"EMAIL_AUTHENTICATION": True}},
    )
    def test_3rd_party_auth_linking_requires_verified_email(self):
        self.u1.email = "the_email@qfield.cloud"
        self.u1.save(update_fields=["email"])

        EmailAddress.objects.create(
            user=self.u1,
            email="the_email@qfield.cloud",
            verified=True,
            primary=True,
        )

        email_address = EmailAddress(
            email="the_email@qfield.cloud",
            verified=False,
        )
        sociallogin = SocialLogin(
            provider=self.dummy_provider, email_addresses=[email_address]
        )

        adapter = SocialAccountAdapter()
        match_result = adapter.authenticate_by_email(sociallogin)

        self.assertIsNone(match_result)
