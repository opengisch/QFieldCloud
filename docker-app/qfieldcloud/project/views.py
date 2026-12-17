from functools import cached_property
from pathlib import Path
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import QuerySet
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django_filters import rest_framework as filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from rest_framework import filters as drf_filters
from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DrfValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from qfieldcloud.core import exceptions, permissions_utils
from qfieldcloud.core.drf_utils import pagination
from qfieldcloud.core.drf_utils.filters import QfcOrderingFilter
from qfieldcloud.core.drf_utils.negotiation import RawFileContentNegotiation
from qfieldcloud.core.models import Job, User
from qfieldcloud.project.enums import ProjectRoleOrigins
from qfieldcloud.project.filters import IncludeArchivedChoices, ProjectFilterSet
from qfieldcloud.project.models import (
    Project,
    ProjectSeed,
    Tag,
    get_slim_project_or_raise,
)
from qfieldcloud.project.serializers import (
    ProjectCreateJSONRequestSerializer,
    ProjectCreateRequestSerializer,
    ProjectDetailSerializer,
    ProjectSeedSerializer,
    ProjectSerializer,
    ProjectThumbnailSerializer,
    ProjectUpdateRequestSerializer,
    PublicProjectsRequestSerializer,
    TagSerializer,
    UserTagsRequestSerializer,
)
from qfieldcloud.project.utils import projectseed_utils
from qfieldcloud.subscription.exceptions import QuotaError


class ProjectViewSetPermissions(permissions.BasePermission):
    def has_permission(self, request, view) -> bool:
        if view.action is None:
            # If `view.action` is `None`, means that we are getting a OPTIONS request.
            # We don't know what it is, so we deny permission.
            return False

        if view.action == "list":
            # The queryset is already filtered by what the user can see
            return True

        user = request.user

        if view.action == "create":
            # The owner of a new project comes from the body, the same place the serializer reads it from.
            owner = request.data.get("owner")

            if owner:
                owner_obj = User.objects.get(username=owner)
            else:
                # If the owner is not in the request, means that the owner
                # should be the user that made the request
                owner_obj = user

            if not permissions_utils.can_create_project(user, owner_obj):
                return False

            clone_from_project_id = request.data.get("clone_from_project")
            if clone_from_project_id:
                clone_from_project = get_slim_project_or_raise(clone_from_project_id)

                if not permissions_utils.can_access_project(user, clone_from_project):
                    return False

            return True

        projectid = permissions_utils.get_url_kwarg(request, "projectid")
        project = get_slim_project_or_raise(projectid)

        if view.action == "retrieve":
            return permissions_utils.can_retrieve_project(user, project)
        elif view.action == "seed":
            return permissions_utils.can_retrieve_project(user, project)
        elif view.action == "seed_xlsform":
            return permissions_utils.can_retrieve_project(user, project)
        elif view.action == "seed_json2qgis":
            return permissions_utils.can_retrieve_project(user, project)
        elif view.action == "destroy":
            return permissions_utils.can_delete_project(user, project)
        elif view.action in ["update", "partial_update"]:
            return permissions_utils.can_update_project(user, project)
        elif view.action == "upload_thumbnail":
            return permissions_utils.can_create_files(user, project)

        return False


@extend_schema_view(
    retrieve=extend_schema(
        description=("Retrieve a project"),
        responses=ProjectDetailSerializer,
    ),
    update=extend_schema(
        description="Update a project",
        request=ProjectUpdateRequestSerializer,
        responses=ProjectSerializer,
    ),
    partial_update=extend_schema(
        description="Partially update a project",
        request=ProjectUpdateRequestSerializer,
        responses=ProjectSerializer,
    ),
    destroy=extend_schema(description="Delete a project"),
    list=extend_schema(
        description="""List projects owned by the authenticated
        user or that the authenticated user has explicit permission to access
        (i.e. she is a project collaborator)""",
    ),
    create=extend_schema(
        description="""Create a new project owned by the specified
        user or organization""",
        # Plain JSON, or multipart/form-data when uploading `xlsform_file`.
        # In a multipart request, `seed` must be sent as a JSON-encoded string.
        request={
            "application/json": ProjectCreateJSONRequestSerializer,
            "multipart/form-data": ProjectCreateRequestSerializer,
        },
        responses=ProjectSerializer,
    ),
    upload_thumbnail=extend_schema(
        description="Update the project thumbnail",
        responses={204: None},
        request=ProjectThumbnailSerializer,
    ),
    seed=extend_schema(
        description="Retrieve the seed of the project",
        responses={
            200: ProjectSeedSerializer,
        },
    ),
    seed_xlsform=extend_schema(
        description="Retrieve the seed xlsform of the project or 404 if no such file exists.",
        responses={
            (200, "application/octet-stream"): OpenApiTypes.BINARY,
            404: None,
        },
    ),
    seed_json2qgis=extend_schema(
        description="Retrieve the seed JSON2QGIS file of the project or 404 if no such file exists.",
        responses={
            (200, "application/octet-stream"): OpenApiTypes.BINARY,
            404: None,
        },
    ),
)
class ProjectViewSet(viewsets.ModelViewSet):
    serializer_class = ProjectSerializer
    lookup_url_kwarg = "projectid"
    permission_classes = [permissions.IsAuthenticated, ProjectViewSetPermissions]
    pagination_class = pagination.QfcLimitOffsetPagination()
    filter_backends = [
        drf_filters.SearchFilter,
        filters.DjangoFilterBackend,
        QfcOrderingFilter,
    ]
    search_fields = ["owner__username", "name"]
    filterset_class = ProjectFilterSet
    ordering_fields = ["owner__username::alias=owner", "name", "created_at"]

    @action(
        detail=True,
        methods=["post"],
        parser_classes=[MultiPartParser],
        serializer_class=ProjectThumbnailSerializer,
        url_path="thumbnail",
    )
    def upload_thumbnail(self, request, projectid):
        """Update project's thumbnail."""
        project = self.get_object()
        serializer = self.get_serializer(project, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_serializer_class(self):
        if self.action == "retrieve":
            return ProjectDetailSerializer

        return super().get_serializer_class()

    def get_queryset(self):
        projects = Project.objects.with_prefetch().for_user(self.request.user)

        if self.action == "list":
            # In the list endpoint, by default we filter out public projects.
            # They can be included with the `include_public` query parameter or
            # the deprecated `include-public` query parameter.
            force_exclude_public = True
            include_public_param = self.request.query_params.get("include-public")
            if include_public_param and include_public_param != "":
                force_exclude_public = False

            include_public_param = self.request.query_params.get("include_public")
            if include_public_param and include_public_param != "":
                force_exclude_public = False

            if force_exclude_public:
                projects = projects.exclude(user_role_origin=ProjectRoleOrigins.PUBLIC)

        if self.action in ("seed", "seed_xlsform", "seed_json2qgis"):
            projects = projects.select_related("seed")

        projects = projects.order_by("-is_featured", "owner__username", "name")

        return projects

    @transaction.atomic
    def perform_create(self, serializer: ProjectSerializer) -> None:
        # The `created_by` field is set to the user that made the request.
        serializer.save(created_by=self.request.user)

        project = serializer.instance
        clone_from_project = serializer.validated_data.get("clone_from_project", None)
        seed_data = serializer.validated_data.get("seed", None)

        if clone_from_project:
            if seed_data and seed_data.get("extent"):
                try:
                    extent = projectseed_utils.get_extent_polygon(seed_data["extent"])
                except DjangoValidationError as err:
                    raise DrfValidationError({"seed": {"extent": err.messages}})
            else:
                extent = None

            ProjectSeed.objects.create(
                project=project,
                extent=extent,
                clone_from_project=clone_from_project,
                settings={
                    "schemaId": ProjectSeed.SETTINGS_SCHEMA_ID,
                },
            )

            Job.objects.create(
                project=project,
                type=Job.Type.CREATE_PROJECT,
                created_by=self.request.user,
            )
        elif seed_data:
            xlsform_file = serializer.validated_data.get("xlsform_file", None)
            json2qgis_file = serializer.validated_data.get("json2qgis_file", None)

            basemaps, extent, xlsform_config = projectseed_utils.build_seed_data(
                basemap_provider=seed_data.get("basemap_provider", "none"),
                basemap_style=seed_data.get("basemap_style", "standard"),
                basemap_url=seed_data.get("basemap_url", ""),
                extent_input=seed_data.get("extent"),
                xlsform_file=xlsform_file,
            )

            ProjectSeed.objects.create(
                project=project,
                settings={
                    "schemaId": ProjectSeed.SETTINGS_SCHEMA_ID,
                    "basemaps": basemaps,
                    "xlsform": xlsform_config,
                },
                extent=extent,
                xlsform_file=xlsform_file,
                json2qgis_file=json2qgis_file,
            )

            Job.objects.create(
                project=project,
                type=Job.Type.CREATE_PROJECT,
                created_by=self.request.user,
            )

    @transaction.atomic
    def perform_update(self, serializer: ProjectSerializer) -> None:
        # Here we do an additional check if the owner has changed. If so, the reciever
        # of the project must have enough storage quota, otherwise the transfer is
        # not permitted.

        # TODO: this should be moved to some more reusable place. Maybe in Project.clean() ?
        # But then it would also be enforced by admin, which we don't want I guess...

        old_owner = serializer.instance.owner
        requested_owner = serializer.validated_data.get("owner")

        if (
            requested_owner is not None
            and requested_owner != old_owner
            and not permissions_utils.can_transfer_project(
                self.request.user, serializer.instance, requested_owner
            )
        ):
            raise exceptions.PermissionDeniedError(
                "Not allowed to transfer the project to the given owner."
            )

        super().perform_update(serializer)
        new_owner = serializer.instance.owner

        # If owner has not changed, no additional check is made
        if old_owner == new_owner:
            return None

        # Owner has changed, we must ensure he has enough quota for that
        # (in this transaction, the project is his already, so we just need to
        # check his quota)
        if new_owner.useraccount.storage_free_bytes < 0:
            # If not, we rollback the transaction
            # (don't give away numbers in message as it's potentially private)
            raise QuotaError("Project storage too large for recipient's quota.")

    def destroy(self, request, projectid):
        # Delete files from storage
        _project = Project.objects.get(id=projectid)

        return super().destroy(request, projectid)

    @action(detail=True, methods=["get"], serializer_class=ProjectSeedSerializer)
    def seed(self, _request: Request, projectid: UUID) -> Response:
        project = self.get_object()

        try:
            project.seed
        except Project.seed.RelatedObjectDoesNotExist:
            raise Http404("Project has no seed.")

        serializer = self.get_serializer(project.seed)

        return Response(serializer.data)

    @action(
        detail=True,
        methods=["get"],
        url_path="seed/xlsform",
        content_negotiation_class=RawFileContentNegotiation,
    )
    def seed_xlsform(self, request: Request, projectid: UUID) -> StreamingHttpResponse:
        project = Project.objects.select_related("seed").get(id=projectid)

        if not project.seed.xlsform_file:
            raise Http404("Project has no XLSForm file.")

        xlsform_file = project.seed.xlsform_file
        extension = Path(xlsform_file.name).suffix.lower()

        return StreamingHttpResponse(
            xlsform_file,
            content_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="xlsform{extension}"',
            },
        )

    @action(
        detail=True,
        methods=["get"],
        url_path="seed/json2qgis",
        content_negotiation_class=RawFileContentNegotiation,
    )
    def seed_json2qgis(
        self, request: Request, projectid: UUID
    ) -> StreamingHttpResponse:
        project = Project.objects.select_related("seed").get(id=projectid)

        if not project.seed.json2qgis_file:
            raise Http404("Project has no json2qgis file.")

        json2qgis_file = project.seed.json2qgis_file
        extension = Path(json2qgis_file.name).suffix.lower()

        return StreamingHttpResponse(
            json2qgis_file,
            content_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="json2qgis{extension}"',
            },
        )


@extend_schema_view(
    get=extend_schema(
        description="List all public projects",
        parameters=[PublicProjectsRequestSerializer],
    )
)
class PublicProjectsListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ProjectSerializer
    pagination_class = pagination.QfcLimitOffsetPagination()
    filter_backends = [QfcOrderingFilter]
    ordering_fields = ["owner__username::alias=owner", "name", "created_at"]

    def get_queryset(self):
        project_qs = (
            Project.objects.for_user(self.request.user)
            .filter(is_public=True)
            .prefetch_related("tags")
            .order_by("-is_featured", "owner__username", "name")
        )

        request_serializer = PublicProjectsRequestSerializer(
            data=self.request.query_params
        )
        request_serializer.is_valid(raise_exception=True)
        include_archived = request_serializer.validated_data.get("include_archived")

        if include_archived == IncludeArchivedChoices.EXCLUDE:
            project_qs = project_qs.exclude_archived()

        return project_qs


class ListUserTagsViewPermissions(permissions.BasePermission):
    def has_permission(self, request, view) -> bool:
        project_id = view.validated_query.get("project_id")
        project = None

        if project_id is not None:
            # The project must belong to the account in the URL, otherwise return 404.
            project = get_object_or_404(Project, pk=project_id, owner=view.account)

        return permissions_utils.can_read_tags(request.user, view.account, project)


@extend_schema_view(
    get=extend_schema(
        description=(
            "Lists tags that the account's projects can use like public and private tags. "
            "They are sorted by name, ignoring case, and at most `AVAILABLE_TAGS_LIMIT` are returned."
        ),
        parameters=[UserTagsRequestSerializer],
    ),
)
class ListUserTagsView(generics.ListAPIView):
    permission_classes = [
        permissions.IsAuthenticated,
        ListUserTagsViewPermissions,
    ]
    serializer_class = TagSerializer

    @cached_property
    def account(self) -> User:
        return get_object_or_404(User, username=self.kwargs["username"])

    @cached_property
    def validated_query(self) -> dict[str, Any]:
        request_serializer = UserTagsRequestSerializer(data=self.request.query_params)
        request_serializer.is_valid(raise_exception=True)

        return request_serializer.validated_data

    def get_queryset(self) -> QuerySet[Tag]:
        tags = Tag.objects.available_for(self.account.pk)
        query = self.validated_query["q"]

        if query:
            tags = tags.filter(name__istartswith=query)

        return tags.only("name")[: settings.AVAILABLE_TAGS_LIMIT]
