import json
import logging
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterable
from datetime import timedelta
from pathlib import Path
from traceback import TracebackException
from typing import TYPE_CHECKING, Any

import docker
import docker.client
import docker.errors
import requests
import sentry_sdk
from constance import config
from django.conf import settings
from django.db import DatabaseError, transaction
from django.forms.models import model_to_dict
from django.utils import timezone
from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.models import (
    ApplyJob,
    ApplyJobDelta,
    Job,
    PackageJob,
    ProcessProjectfileJob,
    Secret,
)
from qfieldcloud.core.utils2 import packages
from qfieldcloud.delta.models import Delta
from qfieldcloud.project.models import QgisProject
from qfieldcloud.project.utils.project_utils import get_qgis_major_version
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

if TYPE_CHECKING:
    from docker.models.containers import Container

logger = logging.getLogger(__name__)

# TODO @suricactus: Delete when QF-6868 Log DEBUG level when DEBUG=True, see https://app.clickup.com/t/QF-6868
if settings.DEBUG:
    logger.setLevel(logging.DEBUG)

RETRY_COUNT = 5
TIMEOUT_ERROR_EXIT_CODE = -1
DOCKER_SIGKILL_EXIT_CODE = 137
TMP_FILE = Path("/tmp")
TRANSFORMATION_GRIDS_PATH = "/transformation_grids"
"""Path inside the worker container where the transformation grids volume `settings.QFIELDCLOUD_TRANSFORMATION_GRIDS_VOLUME_NAME` is mounted."""

TOKEN_EXPIRATION_TIME_BUFFER_S = 60
"""Extra time in seconds for the dedicated worker token to keep the token valid, in addition to `JobRun.container_timeout_secs`. Useful when the worker takes longer to start."""


class JobError(Exception):
    def __init__(self, *args: object, log_as_error: bool = True) -> None:
        """Error that fails the job.

        Args:
            *args: the exception arguments, usually the error message.
            log_as_error: if `False`, the failed job gets logged as info instead of an error, so it won't be sent to Sentry.
        """
        super().__init__(*args)

        self.log_as_error = log_as_error


class JobRun:
    container_timeout_secs = settings.QFIELDCLOUD_WORKER_TIMEOUT_S
    job_class = Job
    command = []

    debug_qgis_container_is_enabled = False
    """Whether the QGIS container is started with `debugpy` enabled, so that a debugger can attach to it."""

    qgis_images: dict[int, str] = {}
    """Mapping of QGIS major version to the corresponding QGIS Docker image name, e.g. `{"qgis3": "qfieldcloud-qgis3"}`."""

    def __init__(self, job_id: str) -> None:
        try:
            self.job_id = job_id
            self.job = self.job_class.objects.select_related().get(id=job_id)
            self.shared_tempdir = Path(tempfile.mkdtemp(dir=TMP_FILE))
        except Exception as err:
            feedback: dict[str, Any] = {}
            tb = TracebackException.from_exception(err)
            feedback["error"] = str(err)
            feedback["error_origin"] = "worker_wrapper"
            feedback["error_class"] = type(err).__name__
            feedback["error_stack"] = "".join(tb.format())

            msg = "Uncaught exception when constructing a JobRun:\n"
            msg += json.dumps(msg, indent=2, sort_keys=True)

            if self.job:
                self.job.status = Job.Status.FAILED
                self.job.feedback = feedback
                self.job.save(update_fields=["status", "feedback"])
                logger.exception(msg, exc_info=err)
            else:
                logger.critical(msg, exc_info=err)

        self.debug_qgis_container_is_enabled = (
            settings.DEBUG and settings.DEBUG_QGIS_DEBUGPY_PORT
        )

        self.qgis_images = {
            3: settings.QFIELDCLOUD_QGIS3_IMAGE_NAME,
            4: settings.QFIELDCLOUD_QGIS4_IMAGE_NAME,
        }

        if self.debug_qgis_container_is_enabled:
            logger.warning(
                f"Debugging is enabled for job {self.job.id}. The worker will wait for debugger to attach on port {settings.DEBUG_QGIS_DEBUGPY_PORT}."
            )

    def get_context(self) -> dict[str, Any]:
        context = model_to_dict(self.job)

        for key, value in model_to_dict(self.job.project).items():
            context[f"project__{key}"] = value

        context["project__id"] = self.job.project.id
        context["project__the_qgis_file_name"] = self.job.project.the_qgis_file_name

        return context

    def get_command(self) -> list[str]:
        context = self.get_context()

        if self.debug_qgis_container_is_enabled:
            debug_flags = [
                "-m",
                "debugpy",
                "--listen",
                f"0.0.0.0:{settings.DEBUG_QGIS_DEBUGPY_PORT}",
                "--wait-for-client",
            ]
        else:
            debug_flags = []

        return [
            p % context
            for p in ["python3", *debug_flags, "entrypoint.py", *self.command]
        ]

    def get_volumes(self) -> list[str]:
        volumes = [
            f"{str(self.shared_tempdir)}:/io/:rw",
            f"{settings.QFIELDCLOUD_TRANSFORMATION_GRIDS_VOLUME_NAME}:{TRANSFORMATION_GRIDS_PATH}:ro",
        ]

        # If the env configuration provides a custom CA, mount it in the worker.
        if Path(settings.QFIELDCLOUD_CUSTOM_CA_FILENAME).exists():
            volumes.append(
                f"{settings.QFIELDCLOUD_CUSTOM_CA_VOLUME_NAME}:{settings.QFIELDCLOUD_CUSTOM_CA_DIR}:ro"
            )

        return volumes

    def get_ports(self) -> dict[str, int]:
        ports = {}

        return ports

    def get_environment(self) -> dict[str, str]:
        extra_envvars = {}

        if Path(settings.QFIELDCLOUD_CUSTOM_CA_FILENAME).exists():
            extra_envvars["REQUESTS_CA_BUNDLE"] = (
                settings.QFIELDCLOUD_CUSTOM_CA_FILENAME
            )

        pgservice_file_contents = ""
        for secret in Secret.objects.for_user_and_project(  # type:ignore
            self.job.triggered_by, self.job.project
        ):
            if secret.type == Secret.Type.ENVVAR:
                extra_envvars[secret.name] = secret.value
            elif secret.type == Secret.Type.PGSERVICE:
                pgservice_file_contents += f"\n{secret.value}"
            else:
                raise NotImplementedError(f"Unknown secret type: {secret.type}")

        # expire the token a bit after the container timeout to avoid edge cases
        token_expires_at = timezone.now() + timedelta(
            seconds=self.container_timeout_secs + TOKEN_EXPIRATION_TIME_BUFFER_S
        )
        token = AuthToken.objects.create(
            user=self.job.created_by,
            client_type=AuthToken.ClientType.WORKER,
            expires_at=token_expires_at,
        )

        environment = {
            **extra_envvars,
            "PGSERVICE_FILE_CONTENTS": pgservice_file_contents,
            "QFIELDCLOUD_EXTRA_ENVVARS": json.dumps(sorted(extra_envvars.keys())),
            "QFIELDCLOUD_TOKEN": token.key,
            "QFIELDCLOUD_URL": settings.QFIELDCLOUD_WORKER_QFIELDCLOUD_URL,
            "QFC_SDK_CONNECT_TIMEOUT_S": str(
                settings.QFIELDCLOUD_WORKER_SDK_CONNECT_TIMEOUT_S
            ),
            "QFC_SDK_READ_TIMEOUT_S": str(
                settings.QFIELDCLOUD_WORKER_SDK_READ_TIMEOUT_S
            ),
            "JOB_ID": self.job_id,
            "PROJ_DOWNLOAD_DIR": TRANSFORMATION_GRIDS_PATH,
            "QT_QPA_PLATFORM": "offscreen",
        }

        return environment

    def get_qgis_image(self) -> str:
        if self.job.project.qgis_version:
            qgis_major_project_version = get_qgis_major_version(
                self.job.project.qgis_version
            )
        else:
            # The safe fallback is to use QGIS 3 until 4.2.x get's widely adopted
            qgis_major_project_version = 3

        if qgis_major_project_version not in self.qgis_images:
            raise JobError(
                f"Unsupported QGIS major version {qgis_major_project_version} for project {self.job.project.id} stored with {self.job.project.qgis_version}."
            )

        return self.qgis_images[qgis_major_project_version]

    def before_docker_run(self) -> None:
        pass

    def after_docker_run(self) -> None:
        pass

    def after_docker_exception(self) -> None:
        pass

    def run(self):
        """The main and first method to be called on `JobRun`.

        Should not be overloaded by inheriting classes,
        they should use `before_docker_run`, `after_docker_run`
        and `after_docker_exception` hooks.
        """
        feedback = {}

        try:
            self.job.status = Job.Status.STARTED
            self.job.started_at = timezone.now()
            self.job.save(update_fields=["status", "started_at"])

            # # # CONCURRENCY CHECK # # #
            # safety check whether there are no concurrent jobs running for that particular project
            # if there are, reset the job back to `PENDING`
            concurrent_jobs_count = (
                self.job.project.jobs.filter(
                    status__in=[Job.Status.QUEUED, Job.Status.STARTED],
                )
                .exclude(pk=self.job.pk)
                .count()
            )

            if concurrent_jobs_count > 0:
                self.job.status = Job.Status.PENDING
                self.job.started_at = None
                self.job.save(update_fields=["status", "started_at"])
                logger.warning(f"Concurrent jobs occured for job {self.job}.")
                sentry_sdk.capture_message(
                    f"Concurrent jobs occured for job {self.job}."
                )
                return
            # # # /CONCURRENCY CHECK # # #

            self.before_docker_run()

            command = self.get_command()

            exit_code, output = self._run_docker(command)

            if exit_code == DOCKER_SIGKILL_EXIT_CODE:
                feedback["error"] = "Docker engine sigkill."
                feedback["error_type"] = "DOCKER_ENGINE_SIGKILL"
                feedback["error_class"] = ""
                feedback["error_origin"] = "container"
                feedback["error_stack"] = ""

                try:
                    self.job.refresh_from_db()
                except Job.DoesNotExist as err:
                    logger.error(
                        "Failed to update job status, probably does not exist in the database.",
                        exc_info=err,
                    )

                    # No further action required, probably received by wrapper's autoclean mechanism when the `Project` is deleted
                    return

            elif exit_code == TIMEOUT_ERROR_EXIT_CODE:
                feedback["error"] = "Worker timeout error."
                feedback["error_type"] = "TIMEOUT"
                feedback["error_class"] = ""
                feedback["error_origin"] = "container"
                feedback["error_stack"] = ""
            else:
                try:
                    with open(self.shared_tempdir.joinpath("feedback.json")) as f:
                        feedback = json.load(f)

                        if feedback.get("error"):
                            feedback["error_origin"] = "container"

                # Global error handler when handling the feedback from a job
                except Exception as err:  # noqa: BLE001
                    if not isinstance(feedback, dict):
                        feedback = {"error_feedback": feedback}

                    tb = TracebackException.from_exception(err)
                    feedback["error"] = str(err)
                    feedback["error_origin"] = "worker_wrapper"
                    feedback["error_class"] = type(err).__name__
                    feedback["error_stack"] = "".join(tb.format())

            feedback["container_exit_code"] = exit_code

            self.job.output = output.decode("utf-8")
            self.job.feedback = feedback
            self.job.save(update_fields=["output", "feedback"])

            if exit_code != 0 or feedback.get("error") is not None:
                self.job.status = Job.Status.FAILED
                self.job.save(update_fields=["status"])

                try:
                    self.after_docker_exception()
                # `after_docker_exception` can raise anything, as it is developed externally
                except Exception as err:  # noqa: BLE001
                    logger.error(
                        "Failed to run the `after_docker_exception` handler.",
                        exc_info=err,
                    )

                return

            # make sure we have reloaded the project, since someone might have changed it already
            self.job.project.refresh_from_db()

            self.after_docker_run()

            shutil.rmtree(str(self.shared_tempdir), ignore_errors=True)

            self.job.finished_at = timezone.now()
            self.job.status = Job.Status.FINISHED
            self.job.save(update_fields=["status", "finished_at"])

        # Global error handler when handling a job
        except Exception as err:  # noqa: BLE001
            # The job is deleted together with its project, which is ok to happen any time while the job is running.
            if not Job.objects.filter(pk=self.job.pk).exists():
                logger.info(
                    f'Job "{self.job.pk}" was deleted while running, '
                    f'probably together with its project "{self.job.project_id}".',
                    exc_info=err,
                )

                # Nothing to do here anymore, there is no job to update.
                return

            tb = TracebackException.from_exception(err)
            feedback["error"] = str(err)
            feedback["error_origin"] = "worker_wrapper"
            feedback["error_class"] = type(err).__name__
            feedback["error_stack"] = "".join(tb.format())

            if isinstance(err, requests.exceptions.ReadTimeout):
                feedback["error_timeout"] = True

            # Expected job failures aren't actual system errors
            # so skip logging them as errors and don't send them to Sentry.
            if isinstance(err, JobError) and not err.log_as_error:
                log_level = logging.INFO
            else:
                log_level = logging.ERROR

            logger.log(
                log_level,
                f'Failed job "{self.job.pk}" for project "{self.job.project_id}":\n'
                f"{json.dumps(feedback, sort_keys=True)}",
                exc_info=err,
            )

            try:
                self.job.status = Job.Status.FAILED
                self.job.feedback = feedback
                self.job.finished_at = timezone.now()

                try:
                    self.after_docker_exception()
                # `after_docker_exception` can raise anything, as it is developed externally
                except Exception as err:  # noqa: BLE001
                    logger.error(
                        "Failed to run the `after_docker_exception` handler.",
                        exc_info=err,
                    )

                self.job.save(update_fields=["status", "feedback", "finished_at"])
            except DatabaseError as err:
                logger.error(
                    "Failed to handle exception and update the job status", exc_info=err
                )

    def _run_docker(self, command: list[str]) -> tuple[int, bytes]:
        assert settings.QFIELDCLOUD_WORKER_QFIELDCLOUD_URL
        assert settings.QFIELDCLOUD_TRANSFORMATION_GRIDS_VOLUME_NAME

        client = docker.from_env()

        volumes = self.get_volumes()
        ports = self.get_ports()
        environment = self.get_environment()

        if settings.DEBUG:
            if self.debug_qgis_container_is_enabled:
                # NOTE the `qgis` container must expose the same port as the one used by `debugpy`,
                # otherwise the vscode debugger won't be able to connect
                # NOTE the port must be passed here and not in the `docker-compose` file,
                # because the `qgis` container is started with docker in docker and the `docker-compose`
                # configuration is valid only for the brief moment when the stack is built and started,
                # but not when new `qgis` containers are started dynamically by the worker wrapper
                ports = {
                    **ports,
                    f"{settings.DEBUG_QGIS_DEBUGPY_PORT}/tcp": settings.DEBUG_QGIS_DEBUGPY_PORT,
                }

                logger.debug(
                    f"Exposing ports from the qgis container for debugging: {ports=}"
                )

            if settings.DEBUG_QGIS_WORKER_HOST_PATH:
                debug_host_path = Path(settings.DEBUG_QGIS_WORKER_HOST_PATH)

                volumes = [
                    *volumes,
                    # allow local development for `docker-qgis`
                    f"{debug_host_path.joinpath('qfc_worker')}:/usr/src/app/qfc_worker:ro",
                    f"{debug_host_path.joinpath('entrypoint.py')}:/usr/src/app/entrypoint.py:ro",
                    # allow local development for `libqfieldsync` if host directory present; requires `PYTHONPATH=/libqfieldsync:${PYTHONPATH}` within the worker container.
                    f"{debug_host_path.joinpath('libqfieldsync')}:/libqfieldsync:ro",
                    # allow local development for `qfieldcloud-sdk-python` if host directory present; requires `PYTHONPATH=/qfieldcloud-sdk-python:${PYTHONPATH}` within the worker container.
                    f"{debug_host_path.joinpath('qfieldcloud-sdk-python')}:/qfieldcloud-sdk-python:ro",
                ]

                logger.debug(
                    f"Mounting host path into qgis container for debugging: {volumes=}"
                )

        logger.info(f"Execute: {' '.join(command)}")

        # `docker_started_at`/`docker_finished_at` tracks the time spent on docker only
        self.job.docker_started_at = timezone.now()
        self.job.save(update_fields=["docker_started_at"])

        container: Container = client.containers.run(  # type:ignore
            self.get_qgis_image(),
            command,
            environment=environment,
            ports=ports,
            volumes=volumes,
            # TODO stream the logs to something like redis, so they can be streamed back in project jobs page to the user live
            # auto_remove=True,
            network=settings.QFIELDCLOUD_DEFAULT_NETWORK,
            detach=True,
            mem_limit=config.WORKER_QGIS_MEMORY_LIMIT,
            cpu_shares=config.WORKER_QGIS_CPU_SHARES,
            labels={
                "qfieldcloud.role": "worker",
                "qfieldcloud.environment": settings.ENVIRONMENT,
                "qfieldcloud.compose_project_name": settings.COMPOSE_PROJECT_NAME,
                "type": self.job.type,
                "job_id": str(self.job.id),
                "project_id": str(self.job.project_id),
            },
        )

        retriable = retry(
            wait=wait_random_exponential(max=10),
            stop=stop_after_attempt(RETRY_COUNT),
            retry=retry_if_exception_type(requests.exceptions.ConnectionError),
            reraise=True,
        )

        # NOTE: here the container exists: whatever happens - e.g. the db is down and `save()` raises,
        # the container must be stopped and removed, otherwise it may stay dangling forever.
        try:
            self.job.container_id = container.id
            self.job.save(update_fields=["docker_started_at", "container_id"])
            logger.info(f"Starting worker {container.id} ...")

            response = {"StatusCode": TIMEOUT_ERROR_EXIT_CODE}

            try:
                # will throw an `requests.exceptions.ConnectionError`, but the container is still alive
                response = container.wait(timeout=self.container_timeout_secs)

                if response["StatusCode"] == DOCKER_SIGKILL_EXIT_CODE:
                    logger.info(
                        "Job canceled, probably due to deleted Project and Jobs.",
                    )

                    # No further action required, received by wrapper's autoclean mechanism when the `Project` is deleted
                    return (
                        response["StatusCode"],
                        b"Job has been cancelled by parent process!",
                    )

            except requests.exceptions.ConnectionError as err:
                logger.exception("Timeout error.", exc_info=err)

            # `docker_started_at`/`docker_finished_at` tracks the time spent on docker only
            self.job.docker_finished_at = timezone.now()
            self.job.save(update_fields=["docker_finished_at"])

            logs = b""
            # Retry reading the logs, as it may fail
            # NOTE when reading the logs of a finished container, it might timeout with an ``.
            # This leads to exception and prevents the container to be removed few lines below.
            # Therefore try reading the logs, as they are important, and if it fails, just use a
            # generic "failed to read logs" message.
            # Similar issue here: https://github.com/docker/docker-py/issues/2266
            try:
                logs = retriable(lambda: container.logs())()
            except requests.exceptions.ConnectionError:
                logs = b"[QFC/Worker/1001] Failed to read logs."
        finally:
            self._cleanup_container(container, retriable)

        logger.info(
            f"Finished execution with code {response['StatusCode']}, logs:\n{logs.decode()}"
        )

        if response["StatusCode"] == TIMEOUT_ERROR_EXIT_CODE:
            logs += f"\nTimeout error! The job failed to finish within {self.container_timeout_secs} seconds!\n".encode()

        return response["StatusCode"], logs

    def _cleanup_container(
        self,
        container: "Container",
        retriable: Callable,
    ) -> None:
        """Stops and removes the worker docker container without raising.

        Args:
            container: The Docker container to stop and remove.
            retriable: A callable that retries the given callable on failure.
        """
        try:
            retriable(lambda: container.stop())()
        except docker.errors.NotFound:
            # already removed, e.g. by the `cancel_orphaned_workers` function
            return
        except Exception as err:
            logger.error(
                f"Failed to stop worker container {container.id}.", exc_info=err
            )

        try:
            # `force=True` kills the container if `stop()` above failed and it is still running
            retriable(lambda: container.remove(force=True))()
        except docker.errors.NotFound:
            # do nothing in case the container was already removed.
            return
        except Exception as err:
            logger.error(
                f"Failed to remove worker container {container.id}.", exc_info=err
            )


class PackageJobRun(JobRun):
    job_class = PackageJob
    command = [
        "package",
        "%(project__id)s",
        "%(project__the_qgis_file_name)s",
        "%(project__packaging_offliner)s",
    ]
    data_last_packaged_at = None

    def before_docker_run(self) -> None:
        # at the start of docker we assume we make the snapshot of the data
        self.data_last_packaged_at = timezone.now()

    def after_docker_run(self) -> None:
        # only successfully finished packaging jobs should update the Project.data_last_packaged_at
        self.job.project.data_last_packaged_at = self.data_last_packaged_at
        self.job.project.save(update_fields=("data_last_packaged_at",))

        packages.delete_obsolete_packages(projects=[self.job.project])


class ApplyDeltaJobRun(JobRun):
    job_class = ApplyJob
    command = [
        "apply_deltas",
        "%(project__id)s",
        "%(project__the_qgis_file_name)s",
        "%(project__unique_constraint_delta_behavior)s",
    ]

    def __init__(self, job_id: str) -> None:
        super().__init__(job_id)

        if self.job.overwrite_conflicts:
            self.command = [*self.command, "--overwrite-conflicts"]

    def _prepare_deltas(self, deltas: Iterable[Delta]) -> dict[str, Any]:
        delta_contents = []
        delta_client_ids = []

        for delta in deltas:
            delta_contents.append(delta.content)

            if "clientId" in delta.content:
                delta_client_ids.append(delta.content["clientId"])

        local_to_remote_pk_deltas = Delta.objects.filter(
            client_id__in=delta_client_ids,
            last_modified_pk__isnull=False,
        ).values(
            "client_id", "content__localLayerId", "content__localPk", "last_modified_pk"
        )

        client_pks_map = {}

        for delta_with_modified_pk in local_to_remote_pk_deltas:
            key = f"{delta_with_modified_pk['client_id']}__{delta_with_modified_pk['content__localLayerId']}__{delta_with_modified_pk['content__localPk']}"
            client_pks_map[key] = delta_with_modified_pk["last_modified_pk"]

        deltafile_contents = {
            "deltas": delta_contents,
            "files": [],
            "id": str(uuid.uuid4()),
            "project": str(self.job.project.id),
            "version": "1.0",
            "clientPks": client_pks_map,
        }

        return deltafile_contents

    @transaction.atomic()
    def before_docker_run(self) -> None:
        deltas = self.job.deltas_to_apply.order_by("created_at")
        deltafile_contents = self._prepare_deltas(deltas)

        self.delta_ids = [d.id for d in deltas]

        ApplyJobDelta.objects.filter(
            apply_job_id=self.job_id,
            delta_id__in=self.delta_ids,
        ).update(status=Delta.Status.STARTED)

        self.job.deltas_to_apply.update(last_status=Delta.Status.STARTED)

        with open(self.shared_tempdir.joinpath("deltafile.json"), "w") as f:
            json.dump(deltafile_contents, f)

    def after_docker_run(self) -> None:
        delta_feedback = self.job.feedback["outputs"]["apply_deltas"]["delta_feedback"]
        is_data_modified = False

        for feedback in delta_feedback:
            delta_id = feedback["delta_id"]
            status = feedback["status"]
            modified_pk = feedback["modified_pk"]

            if status == "status_applied":
                status = Delta.Status.APPLIED
                is_data_modified = True
            elif status == "status_conflict":
                status = Delta.Status.CONFLICT
            elif status == "status_apply_failed":
                status = Delta.Status.NOT_APPLIED
            else:
                status = Delta.Status.ERROR
                # not certain what happened
                is_data_modified = True

            Delta.objects.filter(pk=delta_id).update(
                last_status=status,
                last_feedback=feedback,
                last_modified_pk=modified_pk,
                last_apply_attempt_at=self.job.started_at,
                last_apply_attempt_by=self.job.created_by,
            )

            ApplyJobDelta.objects.filter(
                apply_job_id=self.job_id,
                delta_id=delta_id,
            ).update(
                status=status,
                feedback=feedback,
                modified_pk=modified_pk,
            )

        if is_data_modified:
            self.job.project.data_last_updated_at = timezone.now()
            self.job.project.save(update_fields=("data_last_updated_at",))

    def after_docker_exception(self) -> None:
        Delta.objects.filter(
            id__in=self.delta_ids,
        ).update(
            last_status=Delta.Status.ERROR,
            last_feedback=None,
            last_modified_pk=None,
            last_apply_attempt_at=self.job.started_at,
            last_apply_attempt_by=self.job.created_by,
        )

        ApplyJobDelta.objects.filter(
            apply_job_id=self.job_id,
            delta_id__in=self.delta_ids,
        ).update(
            status=Delta.Status.ERROR,
            feedback=None,
            modified_pk=None,
        )


class ProcessProjectfileJobRun(JobRun):
    job_class = ProcessProjectfileJob
    command = [
        "process_projectfile",
        "%(project__id)s",
        "%(project__the_qgis_file_name)s",
    ]

    def get_context(self, *args) -> dict[str, Any]:
        context = super().get_context(*args)

        assert context.get("project__the_qgis_file_name")

        return context

    def after_docker_run(self) -> None:
        project = self.job.project

        # The QGIS project file could have been deleted during the job execution (job status `STARTED`).
        # Making the processed details outdated and leaving no file version to link them to.
        if not project.has_the_qgis_file:
            raise JobError(
                "The QGIS project file was deleted while the job was running.",
                log_as_error=False,
            )

        details = self.job.feedback["outputs"]["project_details"]["project_details"]

        # Since the `Project.qgis_version` field is newly added, we want to backfill it for old projects that didn't have it set,
        # but the `process_projectfile` job can detect the QGIS version from the project file and return it in the feedback, we can set it here.
        # NOTE `Project.qgis_version` is used by `wrapper.JobRun.get_qgis_image()` to detect
        # the correct QGIS docker image to run the job.
        # Therefore, we cannot use the very similar `QgisProject.qgis_version` field,
        # which is not populated until the first `process_projectfile` job is run.
        if project.qgis_version is None and details.get("qgis_version"):
            project.qgis_version = details["qgis_version"]
            project.save(update_fields=["qgis_version"])

        QgisProject.objects.update_from_details(
            project, project.the_qgis_file.latest_version, details
        )

    def after_docker_exception(self) -> None:
        project = self.job.project

        if hasattr(project, "qgis_project"):
            project.qgis_project.delete()


class CreateProjectJobRun(JobRun):
    job_class = Job
    command = [
        "create_project",
        "%(project__id)s",
    ]

    def get_qgis_image(self) -> str:
        """Picks the QGIS image with the version of the clone project.

        If the clone project doesn't have one, uses the source project's QGIS version.

        A clone's own `qgis_version` is still unset at this point, so
        without this, we'd always fall through to `JobRun.get_qgis_image()`'s
        QGIS 3 default instead of matching the source project's version.
        """
        clone_from_project = None
        if hasattr(self.job.project, "seed"):
            clone_from_project = self.job.project.seed.clone_from_project

        if (
            self.job.project.qgis_version
            or not clone_from_project
            or not clone_from_project.qgis_version
        ):
            return super().get_qgis_image()

        qgis_major_project_version = get_qgis_major_version(
            clone_from_project.qgis_version
        )

        if qgis_major_project_version not in self.qgis_images:
            raise JobError(
                f"Unsupported QGIS major version {qgis_major_project_version} for project {self.job.project.id} cloned from project {clone_from_project.id} stored with {clone_from_project.qgis_version}."
            )

        return self.qgis_images[qgis_major_project_version]


def cancel_orphaned_workers() -> None:
    client: docker.client.DockerClient = docker.from_env()

    try:
        running_workers: list[Container] = client.containers.list(
            filters={
                "label": [
                    "qfieldcloud.role=worker",
                    f"qfieldcloud.environment={settings.ENVIRONMENT}",
                    f"qfieldcloud.compose_project_name={settings.COMPOSE_PROJECT_NAME}",
                ],
            },
        )
    except docker.errors.NotFound:
        # We don't mind empty references since they mean there is no
        # orphan to cancel.
        return

    if len(running_workers) == 0:
        return

    worker_ids = [c.id for c in running_workers]

    worker_with_job_ids = Job.objects.filter(container_id__in=worker_ids).values_list(
        "container_id", flat=True
    )

    # Find all running worker containers where its Project and Job were deleted from the database
    worker_without_job_ids = set(worker_ids) - set(worker_with_job_ids)

    for worker_id in worker_without_job_ids:
        container = client.containers.get(worker_id)
        try:
            container.kill()
            container.remove()
            logger.info(f"Cancel orphaned worker {worker_id}")
        except docker.errors.APIError:
            # Container already removed
            pass
