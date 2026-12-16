import logging
import sys
from collections.abc import Callable
from typing import Any
from unittest import mock

from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connection, connections
from django.test import TransactionTestCase

from qfieldcloud.core.models import Job, PackageJob
from qfieldcloud.core.tests.factories import ProjectFactory
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.project.models import Project

# `worker_wrapper` needs the `docker` package, which is not installed in the `app` image
# where the tests run. Nothing here should start a container, so replace it.
with mock.patch.dict(sys.modules, {"worker_wrapper.wrapper": mock.MagicMock()}):
    from qfieldcloud.core.management.commands import dequeue

logging.disable(logging.CRITICAL)

TEST_LOCK_ID = dequeue.DEQUEUE_ADVISORY_LOCK_ID + 1


class QfcTestCase(QfcContentFixtureMixin, TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()

        # A second DB session, independent from the one used by the code under test.
        self.other_connection = connection.copy()
        self.addCleanup(self.other_connection.close)

        # The test stack may have a real `worker_wrapper` running on the same database.
        # Hold the real lock to keep it away from the jobs created here, and make
        # the code under test use another lock.
        self._execute_in_other_session(
            "SELECT pg_advisory_lock(%s)", [dequeue.DEQUEUE_ADVISORY_LOCK_ID]
        )
        # Runs before the lock is released, so the real worker never sees these jobs.
        self.addCleanup(Job.objects.all().delete)

        for patcher in (
            mock.patch.object(dequeue, "DEQUEUE_ADVISORY_LOCK_ID", TEST_LOCK_ID),
            # do not replace the signal handlers of the test runner, e.g. Ctrl+C
            mock.patch.object(dequeue, "GracefulKiller"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.p2 = ProjectFactory(name="p2", owner=self.u1)

    def _execute_in_other_session(self, sql: str, params: list[Any]) -> None:
        with self.other_connection.cursor() as cursor:
            cursor.execute(sql, params)

    def _dequeue(self) -> Job | None:
        """Runs the `dequeue` command once and returns the job it would have run."""
        command = dequeue.Command()

        with mock.patch.object(command, "_run") as mocked_run:
            call_command(command, single_shot=True)

        if not mocked_run.called:
            return None

        return mocked_run.call_args.args[0]

    def _create_job(self, project: Project) -> PackageJob:
        return PackageJob.objects.create(project=project, created_by=self.u1)

    def test_dequeues_oldest_job_of_a_free_project(self) -> None:
        # 1. Create jobs for two different projects.
        p1_job11 = self._create_job(self.p1)
        p1_job12 = self._create_job(self.p1)
        p2_job21 = self._create_job(self.p2)

        # 2. Ensure the jobs status is PENDING.
        self.assertEqual(p1_job11.status, Job.Status.PENDING)
        self.assertEqual(p1_job12.status, Job.Status.PENDING)
        self.assertEqual(p2_job21.status, Job.Status.PENDING)

        # 3. Dequeue three times. Two jobs of the same project must not be active at once.
        queued_job1 = self._dequeue()
        queued_job2 = self._dequeue()
        queued_job3 = self._dequeue()

        # 4. We can only pick two jobs, since we have only two projects available. The third pick should be empty.
        self.assertIsNotNone(queued_job1)
        self.assertIsNotNone(queued_job2)
        self.assertIsNone(queued_job3)
        # make typing happy
        assert queued_job1 and queued_job2

        # 5. Ensure the dequeued jobs are the expected jobs
        self.assertEqual(queued_job1.id, p1_job11.id)
        self.assertEqual(queued_job2.id, p2_job21.id)

        # 6. Ensure the new status of the dequeued jobs is stored in the database.
        p1_job11.refresh_from_db()
        p2_job21.refresh_from_db()
        self.assertEqual(p1_job11.status, Job.Status.QUEUED)
        self.assertEqual(p2_job21.status, Job.Status.QUEUED)

        # 7. Ensure the only job left is still pending.
        p1_job12.refresh_from_db()
        self.assertEqual(p1_job12.status, Job.Status.PENDING)

    def test_worker_waiting_for_the_lock_skips_the_project_of_the_other_worker(
        self,
    ) -> None:
        # 1. Create two jobs for the first project and one for the second.
        p1_job11 = self._create_job(self.p1)
        _p1_job12 = self._create_job(self.p1)
        p2_job21 = self._create_job(self.p2)

        worker2_jobs: list[Job | None] = []

        def run_worker2_before_lock(
            execute: Callable, sql: str, params: Any, many: bool, context: dict
        ) -> Any:
            # 3. Just before worker1 gets the lock, let worker2 dequeue on its own DB session,
            # as if worker2 was holding the lock and worker1 was waiting for it.
            if "pg_advisory_xact_lock" in sql:
                worker1_connection = connections[DEFAULT_DB_ALIAS]
                connections[DEFAULT_DB_ALIAS] = self.other_connection
                try:
                    worker2_jobs.append(self._dequeue())
                finally:
                    connections[DEFAULT_DB_ALIAS] = worker1_connection

            return execute(sql, params, many, context)

        # 2. Start dequeuing with worker1. Just before it gets the lock, worker2 dequeues in its
        # own transaction, see `run_worker2_before_lock`.
        with connection.execute_wrapper(run_worker2_before_lock):
            worker1_job = self._dequeue()

        # 4. worker2 dequeued once and got the oldest job.
        self.assertEqual(len(worker2_jobs), 1)
        self.assertIsNotNone(worker2_jobs[0])
        # make typing happy
        assert worker2_jobs[0]
        self.assertEqual(worker2_jobs[0].id, p1_job11.id)

        # 5. worker1 must skip the project of the job dequeued by worker2.
        self.assertIsNotNone(worker1_job)
        # make typing happy
        assert worker1_job
        self.assertEqual(worker1_job.id, p2_job21.id)

    def test_lock_timeout_leaves_the_job_for_the_next_attempt(self) -> None:
        p1_job = self._create_job(self.p1)

        # 0. Ensure the job was created properly in `PENDING` status.
        p1_job.refresh_from_db()
        self.assertEqual(p1_job.status, Job.Status.PENDING)

        # 1. Set the advisory lock. This means no jobs can be dequeued until the lock is released.
        self._execute_in_other_session("SELECT pg_advisory_lock(%s)", [TEST_LOCK_ID])

        # 2. Let's try to dequeue waiting for 100ms. We expect the lock to be held and no job to be dequeued.
        with mock.patch.object(dequeue, "DEQUEUE_LOCK_TIMEOUT_MS", 100):
            self.assertIsNone(self._dequeue())

        # 3. Ensure there are no modifications made to the job by dequeue
        p1_job.refresh_from_db()
        self.assertEqual(p1_job.status, Job.Status.PENDING)

        # 4. Now unlock, so we should allow the job to be dequeued
        self._execute_in_other_session("SELECT pg_advisory_unlock(%s)", [TEST_LOCK_ID])

        # 5. Expect the job to be dequeued now.
        job = self._dequeue()

        # 6. The job must be dequeued by now
        self.assertIsNotNone(job)
        # make typing happy
        assert job
        self.assertEqual(job.id, p1_job.id)

        # 7. The new status must be stored in the database
        p1_job.refresh_from_db()
        self.assertEqual(p1_job.status, Job.Status.QUEUED)

    def test_frozen_worker_does_not_block_the_other_workers(self) -> None:
        # 1. Create a single job, that both workers will try to dequeue.
        p1_job = self._create_job(self.p1)

        worker2_jobs: list[Job | None] = []

        def freeze_worker1_while_worker2_dequeues(
            execute: Callable, sql: str, params: Any, many: bool, context: dict
        ) -> Any:
            # 3. worker1 has the lock and is about to select a job,
            # but before worker1 executes anything, we start worker2 to dequeue on its own DB session.
            if "FOR UPDATE" in sql:
                worker1_connection = connections[DEFAULT_DB_ALIAS]
                connections[DEFAULT_DB_ALIAS] = self.other_connection
                try:
                    # This line freezes worker1: both workers run in the same thread, so worker1
                    # cannot continue until worker2 is done. Meanwhile worker1 has an open
                    # transaction, but sends no queries, i.e. "idle in transaction". Postgres
                    # closes the session of worker1 after 500ms, which releases the lock, so
                    # worker2 gets the lock long before its own 5s timeout.

                    # worker2 dequeue
                    worker2_jobs.append(self._dequeue())
                finally:
                    connections[DEFAULT_DB_ALIAS] = worker1_connection

            # 4. worker1 wakes up and sends its query, which fails as its DB session is already
            # closed.
            return execute(sql, params, many, context)

        # 2. Attempt dequeuing with worker1, but freeze it right after it gets the lock,
        # see `freeze_worker1_while_worker2_dequeues`. worker1 must fail instead of running a job.
        with (
            mock.patch.object(dequeue, "DEQUEUE_IDLE_TIMEOUT_MS", 500),
            mock.patch.object(dequeue, "DEQUEUE_LOCK_TIMEOUT_MS", 5_000),
            connection.execute_wrapper(freeze_worker1_while_worker2_dequeues),
            self.assertRaises(DatabaseError),
        ):
            # worker1 dequeue
            self._dequeue()

        # 5. worker2 got the lock and dequeued the job.
        self.assertEqual(len(worker2_jobs), 1)
        self.assertIsNotNone(worker2_jobs[0])
        # make typing happy
        assert worker2_jobs[0]
        self.assertEqual(worker2_jobs[0].id, p1_job.id)

        # 6. The new status must be stored in the database.
        p1_job.refresh_from_db()
        self.assertEqual(p1_job.status, Job.Status.QUEUED)
