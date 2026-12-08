from collections import defaultdict
from datetime import datetime
from typing import TypedDict

from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrOrPromise

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.admin_dashboards.base import (
    BarChartCard,
    BarChartSeries,
    StatBreakdownCard,
    StatCard,
)
from qfieldcloud.core.admin_dashboards.periods_utils import get_period_start
from qfieldcloud.core.models import Job, Person, User
from qfieldcloud.core.templatetags.filters import filesizeformat10
from qfieldcloud.project.models import Project

# Pre assign colors for each job type, the colors are defined in `qfc_admin.css`
JOB_TYPE_COLORS = (
    (Job.Type.PACKAGE, "var(--qfc-chart-series-1)"),
    (Job.Type.DELTA_APPLY, "var(--qfc-chart-series-2)"),
    (Job.Type.PROCESS_PROJECTFILE, "var(--qfc-chart-series-3)"),
    (Job.Type.CREATE_PROJECT, "var(--qfc-chart-series-4)"),
)


class ActiveUsersStats(TypedDict):
    """The stats shared by the active users cards.

    Attributes:
        total: the distinct active users
        web_login_count: the distinct active users that logged in on the web
        client_type_counts: the distinct active users per token client type, a user may count in several client types
        project_active_count: the distinct active users that also pushed a delta or triggered a job
        computed_at: when the stats were computed
    """

    total: int
    web_login_count: int
    client_type_counts: dict[str, int]
    computed_at: datetime


class ActiveSignInsCard(StatCard[ActiveUsersStats]):
    """The active sign-ins for given period."""

    code = "user_signins"
    title = _("User sign-ins")
    hint = _("Unique new user sing-ins.")

    def compute_stats(self, period: str | None = None) -> ActiveUsersStats:
        now = timezone.now()
        period_start = get_period_start(period)

        # Find all tokens that are from interactive clients (e.g. not qfc `workers``) and still active
        active_tokens_qs = (
            AuthToken.objects.values("user", "client_type")
            .filter(
                client_type__in=AuthToken.INTERACTIVE_CLIENT_TYPES,
                user__type=User.Type.PERSON,
                user__is_active=True,
            )
            .filter(
                Q(last_used_at__gte=period_start)
                | Q(
                    last_used_at__isnull=True,
                    created_at__gte=period_start,
                )
            )
        )

        # Find all users that have signed in the Web UI within the period
        persons_qs = Person.objects.values("user_ptr").filter(
            is_active=True,
            last_login__gte=period_start,
        )

        # The total are the unique users that used either a token, or signed in the Web UI
        total_active_users = active_tokens_qs.values("user").union(persons_qs).count()

        # web logins only set `User.last_login` and never touch an `AuthToken`, so they need to be counted separately
        web_login_count = persons_qs.count()

        client_type_rows = (
            active_tokens_qs.order_by()
            .values("client_type")
            .annotate(users_count=Count("user_id", distinct=True))
        )
        client_type_counts: dict[str, int] = defaultdict(int)
        for row in client_type_rows:
            client_type_counts[row["client_type"]] = row["users_count"]

        return {
            "total": total_active_users,
            "web_login_count": web_login_count,
            "client_type_counts": client_type_counts,
            "computed_at": now,
        }


class ActiveSignInsByClientTypeCard(
    ActiveSignInsCard, StatBreakdownCard[ActiveUsersStats]
):
    """The active sign-ins for given period."""

    hint = _(
        "Users who have used a QFieldCloud client. "
        "The total counts each user once, and a user using several clients shows up in multiple rows below. "
    )

    def get_counts_by_label(
        self, stats: ActiveUsersStats
    ) -> list[tuple[StrOrPromise, int]]:
        # The web logins come first, as they are counted separately.
        counts_by_label: list[tuple[StrOrPromise, int]] = [
            (_("Web login"), stats["web_login_count"]),
        ]
        # Then add the counts for each interactive client type.
        for client_type in AuthToken.INTERACTIVE_CLIENT_TYPES:
            count = stats["client_type_counts"].get(client_type.value, 0)
            counts_by_label.append((client_type.label, count))

        return counts_by_label


class NewProjectsCard(BarChartCard):
    """The projects created in the given period, deleted projects are not counted."""

    code = "new_projects"
    title = _("New projects")
    hint = _(
        "Projects created in a given period of time. Deleted projects are not counted."
    )

    def get_series(self) -> list[BarChartSeries]:
        return [
            {
                "key": "new_projects",
                "label": _("New projects"),
                "queryset": Project.objects.all(),
                "color": "var(--color-primary-600)",
            },
        ]


class NewJobsCard(BarChartCard):
    """The jobs created in the given period, stacked per job type."""

    code = "new_jobs"
    title = _("Jobs")
    hint = _("Jobs created in a given period of time, per job type.")

    def get_series(self) -> list[BarChartSeries]:
        series: list[BarChartSeries] = []

        for job_type, color in JOB_TYPE_COLORS:
            series.append(
                {
                    "key": job_type.value,
                    "label": job_type.label,
                    "queryset": Job.objects.filter(type=job_type),
                    "color": color,
                }
            )

        return series


class StorageStats(TypedDict):
    """The stats of the storage card.

    Attributes:
        project_files_bytes: the sum of `Project.file_storage_bytes`
        computed_at: when the stats were computed
    """

    project_files_bytes: int
    computed_at: datetime


class StorageCard(StatCard[StorageStats]):
    """The size of every version of all project files."""

    code = "storage"
    title = _("Total project storage")
    hint = _(
        "Total size of all projects. Includes all file versions for all project files."
    )
    uses_period = False

    def compute_stats(self, period: str | None = None) -> StorageStats:
        """Sums the size of the project files, ignoring the cache."""
        project_files_bytes = Project.objects.aggregate(
            total=Sum("file_storage_bytes", default=0)
        )["total"]

        return {
            "project_files_bytes": project_files_bytes,
            "computed_at": timezone.now(),
        }

    def get_total(self, stats: StorageStats) -> str:
        return filesizeformat10(stats["project_files_bytes"])
