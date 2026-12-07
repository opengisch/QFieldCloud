import inspect
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from operator import itemgetter
from typing import Any, Generic, NotRequired, TypedDict, TypeVar, cast

from constance import config
from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.utils.safestring import SafeString
from django_stubs_ext import StrOrPromise

from qfieldcloud.core.admin_dashboards.utils import (
    DASHBOARD_PERIODS,
    DashboardPeriod,
    get_period,
)

StatsT = TypeVar("StatsT", bound=Mapping[str, object])


@dataclass(frozen=True)
class DashboardEntry:
    """A card of a dashboard and the grid cells it spans.

    Attributes:
        card: the card class to show
        columns: how many grid columns the card spans
        rows: how many grid rows the card spans
    """

    card: "type[AbstractCard[Any]]"
    columns: int = 1
    rows: int = 1


class DashboardCardBreakdownRow(TypedDict):
    """A row of a `StatBreakdownCard`.

    Attributes:
        label: the name of the row
        count: the number shown at the end of the row
        percent: how much of the total this row is, from 0 to 100, also sets how wide its bar is
    """

    label: StrOrPromise
    count: int
    percent: int


class CardContext(TypedDict):
    """The template context every card gets.

    Attributes:
        title: the title in the card header
        hint: the text shown on hover of the info icon next to the title
        stats: the stats of the card, their `computed_at` is shown as "Updated 5 minutes ago"
    """

    title: StrOrPromise
    hint: StrOrPromise
    stats: Mapping[str, object]


class StatCardContext(CardContext):
    """The template context of `admin/dashboards/stat.html`.

    Shows one value formatted in a larger font, e.g. the active users of the period.

    Attributes:
        total: the total, shown in large text
        breakdown: the rows below the total that split it, only from a `StatBreakdownCard`
        subvalue_count: the number at the start of the line below the total, e.g. 1747
        subvalue_text: the text after it, e.g. "worked on projects (25%)"
    """

    total: int | str
    breakdown: NotRequired[list[DashboardCardBreakdownRow]]
    subvalue_count: NotRequired[int]
    subvalue_text: NotRequired[StrOrPromise]


class AbstractCard(ABC, Generic[StatsT]):
    """Base class for a card on an admin dashboard.

    It handles what every card shares and caches its stats under the card's `code`.

    Attributes:
        code: identifies the card in the cache key of its stats, cards with the same `code` share their stats
        template: the template rendering the card
        title: the title at the top of the card
        hint: the text shown when hovering the info icon
        uses_period: whether the stats depend on the period
    """

    code: str
    template: str
    title: StrOrPromise
    hint: StrOrPromise
    uses_period = True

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

        breakdown.sort(key=itemgetter("count"), reverse=True)

        return breakdown

    def get_context_data(self, period: str | None, stats: StatsT) -> StatCardContext:
        context = super().get_context_data(period, stats)
        context["breakdown"] = self.get_breakdown(stats)

        return context


class DashboardContext(TypedDict):
    """The template context of `admin/dashboards/_dashboard.html`.

    Attributes:
        dashboard_cards: the rendered cards, each with `columns`, `rows` and `html`
        dashboard_period: the key of the selected period, e.g. "30d"
        dashboard_period_title: the title of the selected period, e.g. "Last 30 days"
        dashboard_periods: the periods to pick from, `DASHBOARD_PERIODS`
        refresh: whether to show the button clearing the cached stats of every card
    """

    dashboard_cards: list[dict[str, Any]]
    dashboard_period: str
    dashboard_period_title: StrOrPromise
    dashboard_periods: dict[str, DashboardPeriod]
    refresh: bool


def get_dashboard_context(
    request: HttpRequest, dashboard: list[DashboardEntry], refresh: bool = False
) -> DashboardContext:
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
