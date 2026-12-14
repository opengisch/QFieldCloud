from django.test import TestCase

from qfieldcloud.core.admin_dashboards.cards import NewJobsCard
from qfieldcloud.core.admin_dashboards.enums import DashboardPeriod
from qfieldcloud.core.models import Job, ProcessProjectfileJob
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.core.tests.utils import get_noon_days_ago
from qfieldcloud.project.models import Project


def create_job(job_type: Job.Type, project: Project, days_ago: int) -> None:
    job = ProcessProjectfileJob.objects.create(
        project=project, created_by=project.owner
    )
    Job.objects.filter(pk=job.pk).update(
        type=job_type, created_at=get_noon_days_ago(days_ago)
    )


class QfcTestCase(QfcContentFixtureMixin, TestCase):
    def test_new_jobs_card_counts_jobs_per_type_and_calendar_day(self):
        create_job(Job.Type.PACKAGE, self.p1, days_ago=0)
        create_job(Job.Type.PROCESS_PROJECTFILE, self.p1, days_ago=2)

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
