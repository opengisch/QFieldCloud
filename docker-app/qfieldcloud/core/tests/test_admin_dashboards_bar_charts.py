from datetime import datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from qfieldcloud.core.admin_dashboards.cards import NewJobsCard, NewProjectsCard
from qfieldcloud.core.admin_dashboards.enums import DashboardPeriod
from qfieldcloud.core.models import Job, Person, ProcessProjectfileJob
from qfieldcloud.core.tests.utils import setup_subscription_plans
from qfieldcloud.project.models import Project


def get_noon_days_ago(days_ago: int) -> datetime:
    # noon keeps the local calendar day, whatever the time zone and daylight saving time
    day = timezone.localdate() - timedelta(days=days_ago)

    return timezone.make_aware(datetime.combine(day, time(12)))


def create_project(name: str, owner: Person, created_at: datetime) -> Project:
    project = Project.objects.create(name=name, owner=owner)
    Project.objects.filter(pk=project.pk).update(created_at=created_at)

    return project


def create_job(job_type: Job.Type, project: Project, days_ago: int) -> None:
    job = ProcessProjectfileJob.objects.create(
        project=project, created_by=project.owner
    )
    Job.objects.filter(pk=job.pk).update(
        type=job_type, created_at=get_noon_days_ago(days_ago)
    )


class QfcTestCase(TestCase):
    def setUp(self):
        setup_subscription_plans()
        self.owner = Person.objects.create_user(
            username="owner", password="abc123", email="owner@example.com"
        )

    def test_new_projects_card_counts_projects_per_calendar_day(self):
        create_project("today1", self.owner, get_noon_days_ago(0))
        create_project("today2", self.owner, get_noon_days_ago(0))
        create_project("first_day", self.owner, get_noon_days_ago(6))

        stats = NewProjectsCard().compute_stats(DashboardPeriod.LAST_7_DAYS)

        self.assertEqual(
            stats["counts_by_series"]["new_projects"], [1, 0, 0, 0, 0, 0, 2]
        )

    def test_new_projects_card_counts_projects_per_hour_for_a_day(self):
        create_project("last_hour", self.owner, timezone.now() - timedelta(hours=1))

        stats = NewProjectsCard().compute_stats(DashboardPeriod.LAST_24_HOURS)
        counts = stats["counts_by_series"]["new_projects"]

        with self.subTest("Test a day has a bar per hour"):
            self.assertEqual(len(counts), 24)

        with self.subTest(
            "Test the project of an hour ago is in the bar before the current hour"
        ):
            self.assertEqual(counts[22], 1)

    def test_new_jobs_card_counts_jobs_per_type_and_calendar_day(self):
        project = create_project("project", self.owner, get_noon_days_ago(30))
        create_job(Job.Type.PACKAGE, project, days_ago=0)
        create_job(Job.Type.PROCESS_PROJECTFILE, project, days_ago=2)

        stats = NewJobsCard().compute_stats(DashboardPeriod.LAST_7_DAYS)

        self.assertEqual(
            stats["counts_by_series"],
            {
                "package": [0, 0, 0, 0, 0, 0, 1],
                "delta_apply": [0, 0, 0, 0, 0, 0, 0],
                "process_projectfile": [0, 0, 0, 0, 1, 0, 0],
                "create_project": [0, 0, 0, 0, 0, 0, 0],
            },
        )
