import inspect
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from operator import itemgetter
from typing import Any, Generic, NotRequired, TypedDict, TypeVar, cast

from constance import config
from django.conf import settings
from django.core.cache import cache
from django.db.models import QuerySet
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.safestring import SafeString
from django_stubs_ext import StrOrPromise

from qfieldcloud.core.admin_dashboards.bar_charts_utils import (
    BarKind,
    get_bar_heights,
    get_bar_kind,
    get_bar_labels,
    get_bar_positions,
)
from qfieldcloud.core.admin_dashboards.periods_utils import (
    DASHBOARD_PERIODS,
    get_period,
    get_period_duration,
)

StatsT = TypeVar("StatsT", bound=Mapping[str, object])


@dataclass(frozen=True)
class DashboardEntry:
    """A card of a dashboard and the grid cells it spans."""

    card: "type[AbstractCard[Any]]"
    """The card to show."""
    columns: int = 1
    """How many grid columns the card spans."""
    rows: int = 1


class DashboardCardBreakdownRow(TypedDict):
    """A row of a `StatBreakdownCard`."""

    label: StrOrPromise
    """The name of the row."""
    count: int
    """The number shown at the end of the row."""
    percent: int
    """Percentage of the total this row is, a whole number from 0 to 100. Determins the bar size."""


class CardContext(TypedDict):
    """The template context of a card."""

    title: StrOrPromise
    """The card title."""
    hint: StrOrPromise
    """User-facing detailed explanation about the of the card."""
    stats: Mapping[str, object]
    """The stats of the card."""


class StatCardContext(CardContext):
    """The template context of `admin/dashboards/stat.html`.

    Shows one value formatted in a larger font, e.g. the active users of the period.

        subvalue_count:
        subvalue_text: the text after it, e.g. "worked on projects (25%)"
    """

    total: int | str
    """The primary value shown on the card."""
    breakdown: NotRequired[list[DashboardCardBreakdownRow]]
    """The rows below the total that split it, only relevant for cards extending `StatBreakdownCard`."""
    subvalue_count: NotRequired[int]
    """A secondary number on the card."""
    subvalue_text: NotRequired[StrOrPromise]
    """The text next to `subvalue_count`."""


class AbstractCard(ABC, Generic[StatsT]):
    """Base class for a card on an admin dashboard.

    It handles what every card shares and caches its stats under the card's `code`.
    """

    code: str
    """identifies the card in the cache key of its stats, cards with the same `code` share their stats"""
    template: str
    """Path to the template used to render the card."""
    title: StrOrPromise
    """Title of the card."""
    hint: StrOrPromise
    """User-facing detailed explanation about the of the card."""
    uses_period = True
    """Whether the stats depend on the selected dashboard period."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Adds every card class that is not abstract to the `card_registry`."""
        super().__init_subclass__(**kwargs)

        if not inspect.isabstract(cls):
            card_registry.register(cls)

    @classmethod
    def get_cache_key(cls, period: str | None) -> str:
        """Returns the cache key for stats of the card for a given `period`, if any.

        The key ends with the QFieldCloud release, so a deploy never reads stats cached by the previous release.
        """
        if period is None:
            return f"admin:dashboard:{cls.code}:{settings.SENTRY_RELEASE}"

        return f"admin:dashboard:{cls.code}:{period}:{settings.SENTRY_RELEASE}"

    @abstractmethod
    def compute_stats(self, period: str | None = None) -> StatsT:
        """Computes the stats of the card for a given `period` from the database, ignoring the cache."""

    def get_stats(self, period: str | None = None) -> StatsT:
        """Returns the stats of the card for a given `period` from the cache, or computes them and caches them for `ADMIN_DASHBOARDS_CACHE_TTL_MINUTES`.

        A TTL of 0 disables the cache. If the cache is unreachable, the stats are computed on every call.
        """
        cache_ttl_s = config.ADMIN_DASHBOARDS_CACHE_TTL_MINUTES * 60

        # `get_or_set` calls `compute_stats` only when the stats are not cached
        return cast(
            "StatsT",
            cache.get_or_set(
                self.get_cache_key(period),
                partial(self.compute_stats, period),
                cache_ttl_s,
            ),
        )

    def get_context_data(self, period: str | None, stats: StatsT) -> CardContext:
        """Returns the context of the card template."""
        return {
            "title": self.title,
            "hint": self.hint,
            "stats": stats,
        }

    def render(self, period: str) -> SafeString:
        """Returns the HTML of the card for a given `period`."""
        card_period: str | None = None

        if self.uses_period:
            card_period = period

        stats = self.get_stats(card_period)

        return render_to_string(
            self.template, self.get_context_data(card_period, stats)
        )


class CardRegistry:
    def __init__(self) -> None:
        self._card_classes: set[type[AbstractCard[Any]]] = set()

    def register(self, card_class: "type[AbstractCard[Any]]") -> None:
        self._card_classes.add(card_class)

    def clear_cache(self) -> None:
        """Removes the cached stats of every card, for every period, if any, so the next request recomputes them."""
        cache_keys: set[str] = set()

        for card_class in self._card_classes:
            cache_keys.add(card_class.get_cache_key(None))

            for period in DASHBOARD_PERIODS:
                cache_keys.add(card_class.get_cache_key(period))

        cache.delete_many(list(cache_keys))


card_registry = CardRegistry()


class StatCard(AbstractCard[StatsT]):
    """A card showing one total in large text."""

    template = "admin/dashboards/stat.html"

    def get_total(self, stats: StatsT) -> int | str:
        """Returns the total shown on the card, a count or an already formatted value such as a file size.

        Reads the `total` of the stats, override it when the stats keep the total under another key.
        """
        return cast("int | str", stats["total"])

    def get_context_data(self, period: str | None, stats: StatsT) -> StatCardContext:
        context = super().get_context_data(period, stats)

        return {
            **context,
            "total": self.get_total(stats),
        }


class StatBreakdownCard(StatCard[StatsT]):
    """A stat card with extra rows below the total number that split the result into parts, each with a bar showing its own share."""

    should_sort_breakdown_by_value: bool = False

    def get_total(self, stats: StatsT) -> int:
        """Returns the total shown on the card, the count the shares of the rows are calculated from.

        Reads the `total` of the stats, override it when the stats keep the total under another key.
        """
        return cast("int", stats["total"])

    @abstractmethod
    def get_counts_by_label(self, stats: StatsT) -> list[tuple[StrOrPromise, int]]:
        """Returns the label and the count of each row."""

    def get_percent(self, count: int, total: int) -> int:
        """Returns the share of the `count` in the `total` in percent."""
        return round(count * 100 / max(total, 1))

    def get_breakdown(self, stats: StatsT) -> list[DashboardCardBreakdownRow]:
        """Returns the rows, without the ones with a count of 0, sorted by count in descending order."""
        total = self.get_total(stats)
        breakdown: list[DashboardCardBreakdownRow] = []

        for label, count in self.get_counts_by_label(stats):
            if count == 0:
                continue

            breakdown.append(
                {
                    "label": label,
                    "count": count,
                    "percent": self.get_percent(count, total),
                }
            )

        if self.should_sort_breakdown_by_value:
            breakdown.sort(key=itemgetter("count"), reverse=True)

        return breakdown

    def get_context_data(self, period: str | None, stats: StatsT) -> StatCardContext:
        context = super().get_context_data(period, stats)
        context["breakdown"] = self.get_breakdown(stats)

        return context


class BarChartSeries(TypedDict):
    """One group of items counted in a `BarChartCard`.

    Every bar shows all the series stacked on top of each other, each in its own color.

    Attributes:
        key: identifies the series in the cached stats
        label: the name of the series in the legend and the tooltip
        queryset: every item of the series, each counted in the bar its `BarChartCard.date_field` falls in
        color: the color of the bars, a CSS color or a `var(--...)` of the admin theme
    """

    key: str
    label: StrOrPromise
    queryset: QuerySet[Any]
    color: str


class BarChartStats(TypedDict):
    """The stats of a `BarChartCard`."""

    bars: list[datetime]
    """When each bar starts, oldest first."""
    bar_kind: BarKind
    """What each bar covers, an hour, a calendar day or a week."""
    counts_by_series: dict[str, list[int]]
    """The height of each bar, per series `key`."""
    total: int
    """The sum of all bars of all series."""
    computed_at: datetime
    """When the stats were computed."""


class BarChartCardContext(CardContext):
    """The template context of `admin/dashboards/bar_chart.html`.

    Attributes:
        total: the total of all bars, shown in large text
        chart_data: the `Chart.js` data as `JSON`, with the labels of the bars and a dataset per series
        chart_options:
    """

    total: int
    """The sum of the values of all bars."""
    chart_data: str
    """`Chart.js` data as `JSON`, with the labels of the bars and a dataset per series"""
    chart_options: str
    """the `Chart.js` options as `JSON`, see `BarChartCard.get_chart_options`"""


class BarChartCard(AbstractCard[BarChartStats]):
    """A card with a bar chart of the items of a given period.

    A bar covers an hour, a calendar day or a week, depending on how long the period is.
    Several series are stacked in the same bars.

    Attributes:
        date_field: the date field of the items that picks their bar, e.g. `created_at` counts the items created in each bar
    """

    template = "admin/dashboards/bar_chart.html"
    date_field = "created_at"

    @abstractmethod
    def get_series(self) -> list[BarChartSeries]:
        """Returns the series of the chart, each counted in its own bars."""

    def compute_stats(self, period: str | None = None) -> BarChartStats:
        """Counts the items of each series per bar of the `period`, ignoring the cache."""
        period_duration = get_period_duration(period)
        bar_kind = get_bar_kind(period_duration)
        bars = get_bar_positions(period_duration)
        counts_by_series: dict[str, list[int]] = {}
        total = 0

        for series in self.get_series():
            counts = get_bar_heights(
                series["queryset"], bars, bar_kind, self.date_field
            )
            counts_by_series[series["key"]] = counts
            total += sum(counts)

        return {
            "bars": bars,
            "bar_kind": bar_kind,
            "counts_by_series": counts_by_series,
            "total": total,
            "computed_at": timezone.now(),
        }

    def get_total(self, stats: BarChartStats) -> int:
        """Returns the total shown on the card, the sum of all bars of all series."""
        return stats["total"]

    def get_chart_data(self, stats: BarChartStats) -> str:
        """Returns the `Chart.js` data as `JSON`, with the labels of the bars and a dataset per series."""
        datasets = []

        for series in self.get_series():
            datasets.append(
                {
                    "label": str(series["label"]),
                    "data": stats["counts_by_series"][series["key"]],
                    "backgroundColor": series["color"],
                }
            )

        # the labels are made on every view and not cached, so "Today" or "This hour" follows the current time
        labels = get_bar_labels(stats["bars"], stats["bar_kind"])

        return json.dumps({"labels": labels, "datasets": datasets})

    def get_chart_options(self) -> str:
        """Returns the `Chart.js` options as `JSON`, a chart with multiple series stacks them."""
        multiple_series = len(self.get_series()) > 1
        options = {
            "animation": False,
            "maintainAspectRatio": False,
            "datasets": {
                "bar": {
                    "barPercentage": 0.8,
                    "categoryPercentage": 1,
                    "borderRadius": 2,
                    "maxBarThickness": 32,
                },
            },
            "plugins": {
                "legend": {
                    "display": multiple_series,
                    "align": "end",
                    "labels": {
                        "boxHeight": 6,
                        "boxWidth": 6,
                        "pointStyle": "circle",
                        "usePointStyle": True,
                    },
                },
            },
            "scales": {
                "x": {
                    "stacked": multiple_series,
                    "border": {"display": False},
                    "grid": {"display": False},
                    "ticks": {"maxTicksLimit": 8},
                },
                "y": {
                    "stacked": multiple_series,
                    "beginAtZero": True,
                    "border": {"display": False},
                    "grid": {},
                    "ticks": {"maxTicksLimit": 4, "precision": 0},
                },
            },
        }

        return json.dumps(options)

    def get_context_data(
        self, period: str | None, stats: BarChartStats
    ) -> BarChartCardContext:
        context = super().get_context_data(period, stats)

        return {
            **context,
            "total": self.get_total(stats),
            "chart_data": self.get_chart_data(stats),
            "chart_options": self.get_chart_options(),
        }


def get_dashboard_context(
    request: HttpRequest, dashboard: list[DashboardEntry], refresh: bool = False
) -> dict[str, Any]:
    """Returns the template context of a dashboard and its period picker.

    Args:
        request: the request, its `period` parameter picks the period
        dashboard: the cards in the dashboard
        refresh: whether to show the button clearing the cached stats of every card
    """
    period = get_period(request.GET)
    dashboard_cards = []

    for dashboard_entry in dashboard:
        dashboard_cards.append(
            {
                "columns": dashboard_entry.columns,
                "rows": dashboard_entry.rows,
                "html": dashboard_entry.card().render(period),
            }
        )

    return {
        "dashboard_cards": dashboard_cards,
        "dashboard_period": period,
        "dashboard_period_title": DASHBOARD_PERIODS[period]["title"],
        "dashboard_periods": DASHBOARD_PERIODS,
        "refresh": refresh,
    }
