import uuid
from datetime import datetime, timedelta
from typing import ClassVar, TypedDict

from django.contrib.sessions.models import Session
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from qfieldcloud.core.admin import QFieldCloudModelAdmin, qfc_admin_site
from qfieldcloud.core.admin_dashboards.base import (
    BarChartCard,
    BarChartSeries,
    DashboardEntry,
    StatCard,
    card_registry,
    get_dashboard_context,
)
from qfieldcloud.core.admin_dashboards.enums import DashboardPeriod
from qfieldcloud.core.models import Person
from qfieldcloud.core.tests.utils import get_noon_days_ago


class DummyStats(TypedDict):
    total: int
    computed_at: datetime


class DummyStatCard(StatCard[DummyStats]):
    """Records the period of each computation of its stats."""

    code = "test_dummy_stat"
    title = "Dummy stat"
    hint = "A card for tests."

    computed_periods: ClassVar[list[DashboardPeriod]] = []

    def compute_stats(self, period: DashboardPeriod) -> DummyStats:
        self.computed_periods.append(period)

        return {
            "total": len(self.computed_periods),
            "computed_at": timezone.now(),
        }


class DummyPeriodlessStatCard(DummyStatCard):
    code = "test_dummy_periodless_stat"
    uses_period = False

    computed_periods: ClassVar[list[DashboardPeriod]] = []


class DummyBarChartCard(BarChartCard):
    """Counts the sessions per bar by when they expire, the model needs no other rows."""

    code = "test_dummy_bar_chart"
    title = "Dummy bar chart"
    hint = "A card for tests."
    date_field = "expire_date"

    def get_series(self) -> list[BarChartSeries]:
        return [
            {
                "key": "all",
                "label": "All",
                "queryset": Session.objects.all(),
                "color": "red",
            },
        ]


class DummyDashboardAdmin(QFieldCloudModelAdmin):
    dashboard = (DashboardEntry(DummyStatCard),)


def create_session(expire_date: datetime) -> None:
    Session.objects.create(
        session_key=uuid.uuid4().hex, session_data="", expire_date=expire_date
    )


class QfcTestCase(TestCase):
    def setUp(self):
        # memcached is not reset between tests
        card_registry.clear_cache()
        DummyStatCard.computed_periods.clear()
        DummyPeriodlessStatCard.computed_periods.clear()

    def test_card_get_stats_serves_cached_stats_until_cleared(self):
        stats = DummyStatCard().get_stats(DashboardPeriod.LAST_7_DAYS)

        with self.subTest("Test the next read returns the cached stats"):
            self.assertEqual(
                DummyStatCard().get_stats(DashboardPeriod.LAST_7_DAYS), stats
            )
            self.assertEqual(len(DummyStatCard.computed_periods), 1)

        with self.subTest(
            "Test the registry clearing the cache makes the next read recompute the stats"
        ):
            card_registry.clear_cache()
            DummyStatCard().get_stats(DashboardPeriod.LAST_7_DAYS)

            self.assertEqual(len(DummyStatCard.computed_periods), 2)

    def test_card_get_stats_caches_per_period_only_when_the_card_uses_it(self):
        for period in (DashboardPeriod.LAST_7_DAYS, DashboardPeriod.LAST_30_DAYS):
            DummyStatCard().get_stats(period)
            DummyPeriodlessStatCard().get_stats(period)

        self.assertEqual(len(DummyStatCard.computed_periods), 2)
        self.assertEqual(len(DummyPeriodlessStatCard.computed_periods), 1)

    def test_bar_chart_card_counts_items_per_calendar_day(self):
        create_session(get_noon_days_ago(0))
        create_session(get_noon_days_ago(0))
        create_session(get_noon_days_ago(6))
        create_session(get_noon_days_ago(8))

        stats = DummyBarChartCard().compute_stats(DashboardPeriod.LAST_7_DAYS)

        self.assertEqual(stats["counts_by_series"]["all"], [1, 0, 0, 0, 0, 0, 2])
        self.assertEqual(stats["total"], 3)

    def test_bar_chart_card_counts_items_per_hour_for_a_day(self):
        create_session(timezone.now() - timedelta(hours=1))

        stats = DummyBarChartCard().compute_stats(DashboardPeriod.LAST_24_HOURS)
        counts = stats["counts_by_series"]["all"]

        with self.subTest("Test a day has a bar per hour"):
            self.assertEqual(len(counts), 24)

        with self.subTest(
            "Test the item of an hour ago is in the bar before the current hour"
        ):
            self.assertEqual(counts[22], 1)

    def test_dashboard_context_period_get_parameter(self):
        with self.subTest("Test a known period is used"):
            request = RequestFactory().get("/", {"period": "7d"})

            context = get_dashboard_context(request, [])

            self.assertEqual(context["dashboard_period"], DashboardPeriod.LAST_7_DAYS)

        with self.subTest("Test an unknown period falls back to 30 days"):
            request = RequestFactory().get("/", {"period": "365d"})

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

    def test_model_admin_changelist_shows_its_dashboard(self):
        superuser = Person.objects.create_superuser(
            username="superuser", password="secret", email="super@example.com"
        )
        # the changelist template reads the URL name of the current view
        url = reverse("admin:core_person_changelist")
        request = RequestFactory().get(url)
        request.resolver_match = resolve(url)
        request.user = superuser
        model_admin = DummyDashboardAdmin(Person, qfc_admin_site)

        response = model_admin.changelist_view(request)
        response.render()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="qfc-dashboard"')
        self.assertContains(response, DummyStatCard.title)
