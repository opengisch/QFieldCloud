from datetime import timedelta

from django.test import RequestFactory, TestCase
from django.utils import timezone

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.admin_dashboards.base import card_registry, get_dashboard_context
from qfieldcloud.core.admin_dashboards.cards import (
    ActiveSignInsByClientTypeCard,
    ActiveSignInsCard,
    StorageCard,
)
from qfieldcloud.core.admin_dashboards.enums import DashboardPeriod
from qfieldcloud.core.models import Organization, Person
from qfieldcloud.core.tests.utils import setup_subscription_plans


def create_person(username: str, **kwargs) -> Person:
    return Person.objects.create_user(
        username=username,
        password="abc123",
        email=f"{username}@example.com",
        **kwargs,
    )


def set_last_login(user: Person | Organization, days_ago: int) -> None:
    Person.objects.filter(pk=user.pk).update(
        last_login=timezone.now() - timedelta(days=days_ago)
    )


def create_used_token(
    user: Person, client_type: AuthToken.ClientType, days_ago: int
) -> None:
    token = AuthToken.objects.create(user=user, client_type=client_type)
    AuthToken.objects.filter(pk=token.pk).update(
        last_used_at=timezone.now() - timedelta(days=days_ago)
    )


class QfcTestCase(TestCase):
    def setUp(self):
        setup_subscription_plans()
        # memcached is not reset between tests
        card_registry.clear_cache()

    def test_active_users_card_counts_distinct_active_persons(self):
        web_user = create_person("web_user")
        set_last_login(web_user, days_ago=1)

        qfield_user = create_person("qfield_user")
        create_used_token(qfield_user, AuthToken.ClientType.QFIELD, days_ago=2)

        multi_user = create_person("multi_user")
        set_last_login(multi_user, days_ago=1)
        create_used_token(multi_user, AuthToken.ClientType.QFIELD, days_ago=1)
        create_used_token(multi_user, AuthToken.ClientType.QFIELD, days_ago=3)
        create_used_token(multi_user, AuthToken.ClientType.QFIELDSYNC, days_ago=1)

        outdated_user = create_person("outdated_user")
        set_last_login(outdated_user, days_ago=31)
        create_used_token(outdated_user, AuthToken.ClientType.QFIELD, days_ago=31)

        deactivated_user = create_person("deactivated_user", is_active=False)
        set_last_login(deactivated_user, days_ago=1)
        create_used_token(deactivated_user, AuthToken.ClientType.QFIELD, days_ago=1)

        worker_only_user = create_person("worker_only_user")
        create_used_token(worker_only_user, AuthToken.ClientType.WORKER, days_ago=1)

        organization = Organization.objects.create(
            username="org1", organization_owner=create_person("org_owner")
        )
        set_last_login(organization, days_ago=1)

        staff_user = create_person("staff_user", is_staff=True)
        set_last_login(staff_user, days_ago=1)

        stats = ActiveSignInsCard().compute_stats(DashboardPeriod.LAST_30_DAYS)

        with self.subTest(
            "Test that the 'total' counts each active person once and skips 'outdated', 'deactivated', 'worker-only' and 'organization' accounts"
        ):
            self.assertEqual(stats["total"], 4)

        with self.subTest("Test the web login count includes only actual web logins"):
            self.assertEqual(stats["web_login_count"], 3)

        with self.subTest(
            "Test the client type counts each user once per used client type"
        ):
            self.assertEqual(
                stats["client_type_counts"],
                {
                    "qfield": 2,
                    "qfieldsync": 1,
                },
            )

    def test_active_users_card_serves_cached_stats_until_cleared(self):
        set_last_login(create_person("user1"), days_ago=1)
        ActiveSignInsCard().get_stats(DashboardPeriod.LAST_30_DAYS)
        set_last_login(create_person("user2"), days_ago=1)

        with self.subTest(
            "Test the next read returns the cached stats without querying"
        ):
            with self.assertNumQueries(0):
                stats = ActiveSignInsCard().get_stats(DashboardPeriod.LAST_30_DAYS)

            self.assertEqual(stats["total"], 1)

        with self.subTest(
            "Test the by client type card reads the same cached stats without querying"
        ):
            with self.assertNumQueries(0):
                stats = ActiveSignInsByClientTypeCard().get_stats(
                    DashboardPeriod.LAST_30_DAYS
                )

            self.assertEqual(stats["total"], 1)

        with self.subTest(
            "Test the registry clearing the cache makes the next read recompute the stats"
        ):
            card_registry.clear_cache()

            self.assertEqual(
                ActiveSignInsCard().get_stats(DashboardPeriod.LAST_30_DAYS)["total"], 2
            )

    def test_card_cache_key_depends_on_the_period_only_when_the_card_uses_it(self):
        self.assertNotEqual(
            ActiveSignInsCard.get_cache_key(DashboardPeriod.LAST_7_DAYS),
            ActiveSignInsCard.get_cache_key(DashboardPeriod.LAST_30_DAYS),
        )
        self.assertEqual(
            {StorageCard.get_cache_key(period) for period in DashboardPeriod},
            {StorageCard.get_cache_key(DashboardPeriod.LAST_30_DAYS)},
        )

    def test_dashboard_context_uses_the_period_parameter(self):
        request = RequestFactory().get("/", {"period": "7d"})

        context = get_dashboard_context(request, [])

        self.assertEqual(context["dashboard_period"], DashboardPeriod.LAST_7_DAYS)

    def test_dashboard_context_falls_back_to_30_days(self):
        with self.subTest("Test an unknown period falls back to 30 days"):
            request = RequestFactory().get("/", {"period": "666d"})

            context = get_dashboard_context(request, [])

            self.assertEqual(context["dashboard_period"], DashboardPeriod.LAST_30_DAYS)

        with self.subTest("Test an empty period falls back to 30 days"):
            request = RequestFactory().get("/", {"period": ""})

            context = get_dashboard_context(request, [])

            self.assertEqual(context["dashboard_period"], DashboardPeriod.LAST_30_DAYS)

        with self.subTest("Test a missing period falls back to 30 days"):
            request = RequestFactory().get("/", {})

            context = get_dashboard_context(request, [])

            self.assertEqual(context["dashboard_period"], DashboardPeriod.LAST_30_DAYS)
