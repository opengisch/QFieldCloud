import logging
from datetime import datetime
from datetime import timezone as tz
from pathlib import PurePath
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.fields.files import FieldFile
from django.http import FileResponse, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.http import parse_http_date_safe
from rest_framework.request import Request

from qfieldcloud.core import exceptions, permissions_utils
from qfieldcloud.core.exceptions import (
    MultipleProjectsError,
    RestrictedProjectModificationError,
)
from qfieldcloud.core.models import (
    ProcessProjectfileJob,
)
from qfieldcloud.core.utils2.storage import (
    get_attachment_dir_prefix,
)
from qfieldcloud.filestorage.helpers import purge_old_file_versions
from qfieldcloud.filestorage.models import (
    File,
    FileVersion,
)
from qfieldcloud.filestorage.utils import (
    get_qgis_version_from_project_file,
    get_range,
    is_admin_restricted_file,
    is_qgis_project_file,
    validate_filename,
)
from qfieldcloud.project.models import Project

logger = logging.getLogger(__name__)


def upload_project_file_version(
    request: Request,
    project_id: UUID,
    filename: str,
    file_type: File.FileType,
    package_job_id: UUID | None = None,
) -> FileVersion:
    # Only one file allowed to be uploaded at once
    if len(request.FILES.getlist("file")) > 1:
        raise exceptions.MultipleContentsError()

    uploaded_file = request.FILES.get("file")

    if not uploaded_file:
        raise exceptions.EmptyContentError(
            f'Missing file contents for "{filename}" from the request!'
        )

    project = get_object_or_404(
        Project.objects.select_related("the_qgis_file"), id=project_id
    )

    try:
        validate_filename(filename)
    except DjangoValidationError as err:
        logger.error(f"Invalid {filename=}: {err}!")

        raise err

    # check if the project restricts file modification to admins only
    if (
        file_type == File.FileType.PROJECT_FILE
        and (
            is_admin_restricted_file(filename, project.the_qgis_file_name)
            or is_qgis_project_file(filename)
        )
    ) and not permissions_utils.can_modify_qgis_projectfile(request.user, project):
        logger.error(
            f"The project restricts modification of the QGIS project file to managers and administrators for {filename=}!"
        )

        raise RestrictedProjectModificationError(
            "The project restricts modification of the QGIS project file to managers and administrators."
        )

    is_qgis_file = is_qgis_project_file(filename)

    if is_qgis_file and project.is_shared_datasets_project:
        raise exceptions.ValidationError(
            "QGIS project files are not allowed in shared datasets projects."
        )

    # check only one qgs/qgz file per project for project files
    if (
        file_type == File.FileType.PROJECT_FILE
        and is_qgis_file
        and project.the_qgis_file_name is not None
        and PurePath(filename) != PurePath(project.the_qgis_file_name)
    ):
        logger.info(f"Only one QGIS project per project allowed for {filename=}!")

        raise MultipleProjectsError("Only one QGIS project per project allowed")

    qgis_version: str | None = None
    if file_type == File.FileType.PROJECT_FILE and is_qgis_file:
        try:
            qgis_version = get_qgis_version_from_project_file(filename, uploaded_file)
        except ValueError as err:
            logger.exception(
                f"Failed to get QGIS version from project file {filename}: {err}"
            )

            raise exceptions.InvalidQgisProjectFileError(
                f"Invalid QGIS project file: {err}"
            )

    # check if the user has enough storage to upload the file
    if hasattr(request, "auth") and hasattr(request.auth, "client_type"):
        client_type = request.auth.client_type
    else:
        client_type = request.session.get("client_type")

    permissions_utils.check_can_upload_file(
        project,
        client_type,
        uploaded_file.size,
    )

    with transaction.atomic():
        file_version = FileVersion.objects.add_version(
            project=project,
            filename=filename,
            content=uploaded_file,
            file_type=file_type,
            uploaded_by=request.user,
            package_job_id=package_job_id,
        )

        if file_type == File.FileType.PROJECT_FILE:
            # Select for update the project so we can update it.
            # It guarantees there will be no other file upload editing the same project row.
            project = (
                Project.objects.select_related("the_qgis_file", "qgis_project")
                .select_for_update(of=("self",))
                .get(id=project.id)
            )
            update_fields = ["data_last_updated_at"]

            if get_attachment_dir_prefix(project, filename) == "" and (
                is_qgis_file or project.has_the_qgis_file
            ):
                if is_qgis_file:
                    project.the_qgis_file = file_version.file
                    update_fields.append("the_qgis_file")

                running_jobs = ProcessProjectfileJob.objects.unstarted().filter(
                    project=project,
                    created_by=request.user,
                )

                if not running_jobs.exists():
                    ProcessProjectfileJob.objects.create(
                        project=project, created_by=request.user
                    )

            now = timezone.now()
            project.data_last_updated_at = now

            if is_admin_restricted_file(filename, project.the_qgis_file_name):
                update_fields.append("restricted_data_last_updated_at")
                project.restricted_data_last_updated_at = now

            if qgis_version:
                update_fields.append("qgis_version")

                project.qgis_version = qgis_version

            project.save(update_fields=update_fields, recompute_storage=True)
        elif file_type == File.FileType.PACKAGE_FILE:
            # nothing to do when we upload a package file
            pass
        else:
            raise NotImplementedError(f"Unknown FileType: {file_type=}")

    if file_type == File.FileType.PROJECT_FILE:
        purge_old_file_versions(project)
    else:
        # do nothing, only `file_type=PROJECT_FILE` files are versioned, the rest are not versioned
        pass

    return file_version


def download_project_file_version(
    request: Request,
    project_id: UUID,
    filename: str,
    file_type: File.FileType,
    as_attachment: bool = True,
    package_job_id: UUID | None = None,
) -> HttpResponseBase:
    version_id = request.GET.get("version")

    if file_type == File.FileType.PACKAGE_FILE and not package_job_id:
        raise Exception(
            f"When downloading a package file the `package_job_id` should be non-empty, but got {package_job_id=}."
        )

    if version_id:
        filters = Q(
            id=version_id,
            file__project_id=project_id,
            file__name=filename,
            file__file_type=file_type,
        )

        if package_job_id:
            filters &= Q(
                Q(file__package_job_id=package_job_id)
                | Q(file__file_type=File.FileType.PROJECT_FILE)
            )

        file_version = FileVersion.objects.only(
            "content",
            "file_storage",
        ).get(filters)
    else:
        filters = Q(
            project_id=project_id,
            name=filename,
            file_type=file_type,
        )

        if package_job_id:
            filters &= Q(
                Q(package_job_id=package_job_id)
                | Q(file_type=File.FileType.PROJECT_FILE)
            )

        file = (
            File.objects.only(
                "latest_version__content",
                "latest_version__file_storage",
            )
            .select_related("latest_version")
            .get(filters)
        )

        assert file.latest_version

        file_version = file.latest_version

    return download_field_file(
        request,
        file_version.content,
        filename,
        as_attachment,
    )


def download_field_file(
    request: Request,
    field_file: FieldFile,
    filename: str | None = None,
    as_attachment: bool = False,
) -> HttpResponseBase:
    if not filename:
        filename = field_file.name

    # While we should always have a filename, either as a parameter, or obtained from the uploaded file itself,
    # we can be paranoid and check if there is a one.
    # This scenario is more to prevent developers from mistakes, rather than real world situation.
    if not filename:
        raise Exception("Missing filename in `download_field_file`!")

    range = get_range(request, field_file.size)

    # Assume that if the request has the X-Forwarded-For header,
    # we are behind a nginx proxy and we can use `X-Accel-Redirect`.
    if "X-Forwarded-For" in request.headers and not settings.IN_TEST_SUITE:
        # this is the relative path of the file, including the containing directories.
        # We cannot use `ContentFile.path` with object storage, as there is no concept for "absolute path".
        storage_filename = field_file.name
        parameters: dict[str, str | datetime] = {}

        if_match_etags = request.headers.get("if-match", "")
        if_none_match_etags = request.headers.get("if-none-match", "")
        if_modified_since_int = parse_http_date_safe(
            request.headers.get("if-modified-since", "")
        )
        if_unmodified_since_int = parse_http_date_safe(
            request.headers.get("if-unmodified-since", "")
        )

        if if_match_etags:
            parameters["IfMatch"] = if_match_etags

        if if_none_match_etags:
            parameters["IfNoneMatch"] = if_none_match_etags

        if if_modified_since_int:
            parameters["IfModifiedSince"] = datetime.fromtimestamp(
                if_modified_since_int, tz=tz.utc
            )

        if if_unmodified_since_int:
            parameters["IfUnmodifiedSince"] = datetime.fromtimestamp(
                if_unmodified_since_int, tz=tz.utc
            )

        if as_attachment:
            parameters.update(
                {
                    "ResponseContentType": "application.force-download",
                    "ResponseContentDisposition": f'attachment;filename="{filename}"',
                }
            )

        url = field_file.storage.url(
            storage_filename,
            parameters=parameters,  # type: ignore
            # keep it a low number, in seconds
            expire=600,  # type: ignore
            http_method="GET",  # type: ignore
        )

        # Let's NGINX handle the redirect to the storage and streaming the file contents back to the client
        response = HttpResponse()
        response["X-Accel-Redirect"] = "/storage-download/"
        response["redirect_uri"] = url

        if range:
            response["file_range"] = range.header

        field_file.storage.patch_nginx_download_redirect(response)  # type: ignore

        return response
    elif settings.DEBUG or settings.IN_TEST_SUITE:
        if range:
            file = field_file.open()

            file.seek(range.start)
            content = file.read(range.length)

            response = HttpResponse(
                content, status=206, content_type="application/octet-stream"
            )

            response["Content-Range"] = (
                f"bytes {range.start}-{range.end}/{range.total_size}"
            )
            response["Content-Length"] = str(range.length)
            response["Accept-Ranges"] = "bytes"

            return response

        return FileResponse(
            field_file.open(),
            as_attachment=as_attachment,
            filename=filename,
        )

    raise Exception(
        "Expected to either run behind nginx proxy, debug mode or within a test suite."
    )


def delete_project_file_version(
    request: Request,
    project_id: UUID,
    filename: str,
) -> None:
    """Deletes a given project file, or if the version is passed, only specific version.

    The version can be passed either with `version` query parameter or `x-file-version` header.

    Args:
        request: The Django request
        project_id: Project ID
        filename: The filename to be deleted

    Raises:
        Exception: Raised when the passed `version` will delete the only `FileVersion` remaining for that file.
        ObjectNotFoundError: Raised when the requested file is not found.
        ObjectNotFoundError: Raised when the requested file version is not found.
    """
    version_id = request.GET.get("version", request.headers.get("x-file-version"))

    try:
        if version_id:
            file_versions_qs = FileVersion.objects.filter(
                file__name=filename,
                file__project_id=project_id,
                file__file_type=File.FileType.PROJECT_FILE,
            )

            if file_versions_qs.count() <= 1:
                raise exceptions.ExplicitDeletionOfLastFileVersionError(
                    f"The requested {filename=} with {version_id=} for {project_id=} is the only file version, which prevents it from deletion!"
                )

            object_to_delete = file_versions_qs.get(id=version_id)
        else:
            object_to_delete = File.objects.get(
                project_id=project_id,
                name=filename,
                file_type=File.FileType.PROJECT_FILE,
            )
    except File.DoesNotExist:
        raise exceptions.ObjectNotFoundError(
            detail=f"The requested {filename=} for {project_id=} does not exist!"
        )
    except FileVersion.DoesNotExist:
        raise exceptions.ObjectNotFoundError(
            detail=f"The requested {version_id=} of {filename=} for {project_id=} does not exist!"
        )

    # Capture the QGIS project filename before deleting, since deleting the
    # QGIS project file itself nulls `Project.the_qgis_file`,
    # which would make the restricted-file check below always miss the file
    # actually being deleted.
    qgis_file_name_before_delete = Project.objects.get(id=project_id).the_qgis_file_name

    object_to_delete.delete()

    with transaction.atomic():
        project = (
            Project.objects.select_related("the_qgis_file")
            .select_for_update(of=("self",))
            .get(id=project_id)
        )
        update_fields = ["data_last_updated_at"]

        now = timezone.now()
        project.data_last_updated_at = now

        if is_admin_restricted_file(filename, qgis_file_name_before_delete):
            update_fields.append("restricted_data_last_updated_at")
            project.restricted_data_last_updated_at = now

        if is_qgis_project_file(filename):
            file_qs = File.objects.with_type_project().filter(
                name=filename,
                project_id=project_id,
            )
            qgis_version = None

            if file_qs.exists():
                assert file_qs.count() == 1

                # Recalculate the QGIS version based on the remaining file.
                # Let's say we have `p.qgs` which has file version 1 (QGIS 4.0) and file version 2 (QGIS 4.2), and we delete file version 2,
                # then we should recalculate the QGIS version based on file version 1 (QGIS 4.0),
                # rather than keeping the QGIS version from the deleted file version 2 (QGIS 4.2).
                with file_qs.first().latest_version.content.open() as fh:
                    qgis_version = get_qgis_version_from_project_file(filename, fh)

                # Repoint the FK to the remaining file, since the file it
                # previously pointed to was just deleted above.
                project.the_qgis_file = file_qs.first()
            else:
                project.the_qgis_file = None

            project.qgis_version = qgis_version
            update_fields.append("qgis_version")
            update_fields.append("the_qgis_file")

        project.save(update_fields=update_fields, recompute_storage=True)
