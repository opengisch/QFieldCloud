import logging
import signal
from time import sleep
from typing import Any

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandParser
from django.db import OperationalError, connection, transaction
from psycopg2.errors import LockNotAvailable
from qfieldcloud.core.models import Job
from worker_wrapper.wrapper import (
    ApplyDeltaJobRun,
    CreateProjectJobRun,
    JobRun,
    PackageJobRun,
    ProcessProjectfileJobRun,
    cancel_orphaned_workers,
)

logger = logging.getLogger(__name__)

# We will use advisory locks to ensure that only one worker is querying the database at a time.
# The advisory lock ID must be the same across all workers, so they can wait each other.
DEQUEUE_ADVISORY_LOCK_ID = 18_102_002

# How long a worker waits for its turn to dequeue, before it gives up and tries again later.
DEQUEUE_LOCK_TIMEOUT_MS = 10_000

# How long a worker may hold the lock without running a query, before Postgres closes its session.
# Otherwise a frozen or disconnected worker would block all the other workers from dequeuing.
DEQUEUE_IDLE_TIMEOUT_MS = 30_000


class GracefulKiller:
    alive = True

    def __init__(self) -> None:
        signal.signal(signal.SIGINT, self._kill)
        signal.signal(signal.SIGTERM, self._kill)

    def _kill(self, *_args: Any) -> None:
        self.alive = False


class Command(BaseCommand):
    help = "Dequeue QFieldCloud Jobs from the DB"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--single-shot", action="store_true", help="Don't run infinite loop."
        )

    def handle(
        self,
        *args: Any,
        single_shot: bool | None = None,
        **kwargs: Any,
    ) -> None:
        logging.info("Dequeue QFieldCloud Jobs from the DB")
        killer = GracefulKiller()

        while killer.alive:
            # the worker-wrapper caches outdated ContentType ids during tests since
            # the worker-wrapper and the tests reside in different containers
            if settings.DATABASES["default"]["NAME"].startswith("test_"):
                ContentType.objects.clear_cache()

            cancel_orphaned_workers()

            with connection.cursor() as cursor:
                # NOTE `pg_is_in_recovery` returns `FALSE` if connected to the master node
                cursor.execute("SELECT pg_is_in_recovery()")
                # there is no way `cursor.fetchone()` returns no rows, therefore ignore the type warning
                if cursor.fetchone()[0]:  # type: ignore
                    raise Exception(
                        "Expected `worker_wrapper` to be connected to the master DB node!"
                    )

            queued_job = None

            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT set_config('lock_timeout', %s, true)",
                            [f"{DEQUEUE_LOCK_TIMEOUT_MS}ms"],
                        )
                        cursor.execute(
                            "SELECT set_config('idle_in_transaction_session_timeout', %s, true)",
                            [f"{DEQUEUE_IDLE_TIMEOUT_MS}ms"],
                        )
                        # Only one worker at a time can pick a job, otherwise two workers might
                        # pick jobs of the same project. Released at the end of the transaction.
                        # NOTE the isolation level must remain `READ COMMITTED` (the default), so
                        # the query below sees what the other workers committed during the wait.
                        cursor.execute(
                            "SELECT pg_advisory_xact_lock(%s)",
                            [DEQUEUE_ADVISORY_LOCK_ID],
                        )

                    busy_projects_ids_qs = Job.objects.filter(
                        status__in=[
                            Job.Status.QUEUED,
                            Job.Status.STARTED,
                        ]
                    ).values("project_id")

                    # select all the pending jobs, that their project has no other active job
                    jobs_qs = (
                        Job.objects.select_for_update(skip_locked=True)
                        .filter(status=Job.Status.PENDING)
                        .exclude(project_id__in=busy_projects_ids_qs)
                        .order_by("created_at")
                    )

                    # each `worker_wrapper` or `dequeue.py` script can handle only one job and we handle the oldest
                    queued_job = jobs_qs.first()

                    # there might be no jobs in the queue
                    if queued_job:
                        logger.info(f"Dequeued job {queued_job.id}, run!")

                        queued_job.status = Job.Status.QUEUED
                        queued_job.save(update_fields=["status"])
            except OperationalError as err:
                # Any other that `LockNotAvailable` must be rethrown.
                if not isinstance(err.__cause__, LockNotAvailable):
                    raise

                # So we cannot acquire lock in sensible time, so we cleanup the current queued_job and try again.
                queued_job = None

                logger.warning(
                    "Timed out waiting for another worker to dequeue, will try again.",
                    exc_info=err,
                )

            if queued_job:
                self._run(queued_job)
                queued_job = None
            else:
                if single_shot:
                    break

                for _i in range(settings.QFIELDCLOUD_WORKER_DEQUEUE_INTERVAL_S):
                    if killer.alive:
                        cancel_orphaned_workers()
                        sleep(1)

            if single_shot:
                break

    def get_job_mapping(self) -> dict[Job.Type, type[JobRun]]:
        return {
            Job.Type.PACKAGE: PackageJobRun,
            Job.Type.DELTA_APPLY: ApplyDeltaJobRun,
            Job.Type.PROCESS_PROJECTFILE: ProcessProjectfileJobRun,
            Job.Type.CREATE_PROJECT: CreateProjectJobRun,
        }

    def _run(self, job: Job) -> None:
        job_run_classes = self.get_job_mapping()

        if job.type in job_run_classes:
            job_run_class = job_run_classes[job.type]
        else:
            raise NotImplementedError(f"Unknown job type {job.type}")

        job_run = job_run_class(job.id)
        job_run.run()
