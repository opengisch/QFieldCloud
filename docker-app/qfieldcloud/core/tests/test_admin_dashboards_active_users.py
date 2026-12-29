import uuid

from django.test import TestCase

from qfieldcloud.core.admin_dashboards.base import card_registry
from qfieldcloud.core.admin_dashboards.cards import ActiveUsersCard
from qfieldcloud.core.admin_dashboards.enums import DashboardPeriod
from qfieldcloud.core.models import Job, Person, ProcessProjectfileJob
from qfieldcloud.core.tests.factories import PersonFactory
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.core.tests.utils import get_noon_days_ago
from qfieldcloud.delta.models import Delta


def create_job(user: Person, project, days_ago: int) -> None:
    job = ProcessProjectfileJob.objects.create(project=project, created_by=user)
    Job.objects.filter(pk=job.pk).update(created_at=get_noon_days_ago(days_ago))


def create_delta(user: Person, project, days_ago: int) -> None:
    delta = Delta.objects.create(
        deltafile_id=uuid.uuid4(),
        project=project,
        content={},
        client_id=uuid.uuid4(),
        created_by=user,
    )
    Delta.objects.filter(pk=delta.pk).update(created_at=get_noon_days_ago(days_ago))


class QfcTestCase(QfcContentFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()

        # memcached is not reset between tests
        card_registry.clear_cache()

    def test_active_users_card_counts_persons_with_jobs_or_deltas_in_the_period(
        self,
    ):
        job_user = PersonFactory(username="job_user")
        create_job(job_user, self.p1, days_ago=1)

        delta_user = PersonFactory(username="delta_user")
        create_delta(delta_user, self.p1, days_ago=2)

        both_user = PersonFactory(username="both_user")
        create_job(both_user, self.p1, days_ago=1)
        create_job(both_user, self.p1, days_ago=3)
        create_delta(both_user, self.p1, days_ago=1)

        outdated_user = PersonFactory(username="outdated_user")
        create_job(outdated_user, self.p1, days_ago=10)
        create_delta(outdated_user, self.p1, days_ago=10)

        # signing in alone does not make a user active
        PersonFactory(username="idle_user")

        stats = ActiveUsersCard().compute_stats(DashboardPeriod.LAST_7_DAYS)

        self.assertEqual(stats["total"], 3)
