from pathlib import Path
from typing import Any

from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext as _
from django_stubs_ext import StrOrPromise
from rest_framework import serializers
from rest_framework.request import Request

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core import exceptions
from qfieldcloud.core.models import (
    ApplyJob,
    Job,
    Organization,
    OrganizationMember,
    PackageJob,
    Person,
    ProcessProjectfileJob,
    ProjectCollaborator,
    Team,
    TeamMember,
    User,
)
from qfieldcloud.delta.models import Delta
from qfieldcloud.filestorage.serializers import FileWithVersionsSerializer
from qfieldcloud.project.models import (
    Project,
)


def get_avatar_url(user: User, request: Request | None = None) -> StrOrPromise | None:
    if user.type == user.Type.TEAM:
        return None

    if not user.useraccount.avatar:
        return None

    filename = user.useraccount.avatar.name
    file_extension = Path(filename).suffix

    reversed_uri = reverse(
        "filestorage_named_avatars",
        kwargs={
            "public_id": user.public_id,
            "filename": f"avatar.{file_extension}",
        },
    )

    if request:
        return request.build_absolute_uri(reversed_uri)
    else:
        return reversed_uri


class UserSerializer:
    class Meta:
        model = User
        fields = ("username",)


class LayerSerializer(serializers.Serializer):
    id = serializers.CharField()
    filepath = serializers.CharField(
        source="filename", allow_blank=True, required=False
    )
    datasource = serializers.CharField(allow_blank=True, required=False)
    crs = serializers.CharField(required=False)
    type_name = serializers.CharField(required=False)
    is_localized = serializers.BooleanField()
    error_code = serializers.CharField(required=False)
    error_summary = serializers.CharField(required=False)


class CompleteUserSerializer(serializers.ModelSerializer):
    avatar_url = serializers.SerializerMethodField()

    def get_avatar_url(self, obj):
        return get_avatar_url(obj, self.context.get("request"))

    class Meta:
        model = User
        fields = (
            "username",
            "type",
            "full_name",
            "email",
            "avatar_url",
            "first_name",
            "last_name",
        )
        read_only_fields = ("full_name", "avatar_url")


class CreateUserSerializer(serializers.ModelSerializer):
    """Serializer for programmatic Person account creation."""

    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    class Meta:
        model = Person
        fields = ("username", "password", "email", "first_name", "last_name")
        extra_kwargs = {
            "email": {"required": True},
            "first_name": {"required": False, "default": ""},
            "last_name": {"required": False, "default": ""},
        }

    def validate_email(self, value: str) -> str:
        if Person.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError(
                _("This email is already taken by another user!")
            )

        return value

    def create(self, validated_data: dict[str, Any]) -> Person:
        return Person.objects.create_user(
            has_accepted_tos=False,
            **validated_data,
        )


class PublicInfoUserSerializer(serializers.ModelSerializer):
    avatar_url = serializers.SerializerMethodField()
    username_display = serializers.SerializerMethodField()

    def get_avatar_url(self, obj):
        return get_avatar_url(obj, self.context.get("request"))

    def get_username_display(self, obj):
        if obj.type == obj.Type.TEAM:
            team = Team.objects.get(id=obj.id)
            return team.username.replace(f"@{team.team_organization.username}/", "")
        else:
            return obj.username

    class Meta:
        model = User
        fields = (
            "username",
            "type",
            "full_name",
            "avatar_url",
            "username_display",
        )
        read_only_fields = ("full_name", "avatar_url", "username_display")


class OrganizationSerializer(serializers.ModelSerializer):
    organization_owner = serializers.StringRelatedField()
    members = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    membership_role = serializers.CharField(read_only=True)
    membership_role_origin = serializers.CharField(read_only=True)
    membership_is_public = serializers.BooleanField(
        read_only=True, source="membership_role_is_public"
    )
    teams = serializers.SerializerMethodField()

    def get_members(self, obj):
        return [
            m["member__username"]
            for m in OrganizationMember.objects.filter(
                organization=obj, is_public=True
            ).values("member__username")
        ]

    def get_teams(self, obj: Organization) -> list[str]:
        """Implementation of `SerializerMethodField` for `teams`. Returns list of team names."""
        team_qs = (
            Team.objects.filter(team_organization=obj)
            .select_related("team_organization")
            .only("username", "team_organization__username")
        )

        return [t.teamname for t in team_qs]

    def get_avatar_url(self, obj):
        return get_avatar_url(obj, self.context.get("request"))

    class Meta:
        model = Organization
        fields = (
            "username",
            "type",
            "email",
            "avatar_url",
            "members",
            "organization_owner",
            "membership_role",
            "membership_role_origin",
            "membership_is_public",
            "teams",
        )


class ProjectCollaboratorSerializer(serializers.ModelSerializer):
    collaborator = serializers.SlugRelatedField(
        slug_field="username",
        queryset=User.objects.filter(type__in=(User.Type.PERSON, User.Type.TEAM)),
        help_text="Username of the person or team to add",
    )
    created_by = serializers.StringRelatedField()
    updated_by = serializers.StringRelatedField()

    class Meta:
        model = ProjectCollaborator
        fields = (
            "project_id",
            "collaborator",
            "role",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
        )


class OrganizationMemberSerializer(serializers.ModelSerializer):
    organization = serializers.StringRelatedField()
    member = serializers.StringRelatedField()

    class Meta:
        model = OrganizationMember
        fields = (
            "organization",
            "member",
            "role",
            "is_public",
        )


class TokenSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username")
    expires_at = serializers.DateTimeField()
    type = serializers.CharField(source="user.type")
    first_name = serializers.CharField(source="user.first_name")
    last_name = serializers.CharField(source="user.last_name")
    full_name = serializers.CharField(source="user.full_name")
    token = serializers.CharField(source="key")
    email = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()

    def get_email(self, obj):
        return obj.user.email

    def get_avatar_url(self, obj):
        return get_avatar_url(obj.user, self.context.get("request"))

    class Meta:
        model = AuthToken
        fields = (
            "token",
            "expires_at",
            "username",
            "type",
            "email",
            "avatar_url",
            "first_name",
            "last_name",
            "full_name",
        )
        read_only_fields = (
            "token",
            "expires_at",
            "full_name",
            "avatar_url",
        )


class StatusChoiceField(serializers.ChoiceField):
    def to_representation(self, obj):
        return self._choices[obj]

    def to_internal_value(self, data):
        for i in self._choices:
            if self._choices[i] == data:
                return i

        raise serializers.ValidationError(
            "Invalid status. Acceptable values are {}.".format(
                list(self._choices.values())
            )
        )


class DeltaSerializer(serializers.ModelSerializer):
    created_by = serializers.StringRelatedField()
    status = serializers.SerializerMethodField()
    output = serializers.CharField(source="last_feedback")

    def get_status(self, obj):
        if obj.last_status == Delta.Status.PENDING:
            return "STATUS_PENDING"
        elif obj.last_status == Delta.Status.STARTED:
            return "STATUS_BUSY"
        elif obj.last_status == Delta.Status.APPLIED:
            return "STATUS_APPLIED"
        elif obj.last_status == Delta.Status.CONFLICT:
            return "STATUS_CONFLICT"
        elif obj.last_status == Delta.Status.NOT_APPLIED:
            return "STATUS_NOT_APPLIED"
        elif obj.last_status == Delta.Status.ERROR:
            return "STATUS_ERROR"
        elif obj.last_status == Delta.Status.IGNORED:
            return "STATUS_IGNORED"
        elif obj.last_status == Delta.Status.UNPERMITTED:
            return "STATUS_UNPERMITTED"
        else:
            return "STATUS_ERROR"

    class Meta:
        model = Delta
        fields = (
            "id",
            "deltafile_id",
            "created_by",
            "created_at",
            "updated_at",
            "status",
            "output",
            "last_status",
            "last_feedback",
            "content",
        )


class ExportJobSerializer(serializers.ModelSerializer):
    # TODO layers used to hold information about layer validity. No longer needed.
    layers = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField(initial="STATUS_ERROR")

    def get_initial(self):
        if self.instance is None:
            return {
                "layers": None,
                "output": "",
                "status": "STATUS_ERROR",
            }

        return super().get_initial()

    def get_layers(self, obj):
        if not obj.feedback:
            return None

        if obj.status != Job.Status.FINISHED:
            return None

        if obj.feedback.get("feedback_version") == "2.0":
            return obj.feedback["outputs"]["qgis_layers_data"]["layers_by_id"]
        else:
            steps = obj.feedback.get("steps", [])
            if len(steps) > 2 and steps[1].get("stage", 1) == 2:
                return steps[1]["outputs"]["layer_checks"]

        return None

    def get_status(self, obj):
        if obj.status == Job.Status.PENDING:
            return "STATUS_PENDING"
        elif obj.status == Job.Status.QUEUED:
            return "STATUS_BUSY"
        elif obj.status == Job.Status.STARTED:
            return "STATUS_BUSY"
        elif obj.status == Job.Status.STOPPED:
            return "STATUS_BUSY"
        elif obj.status == Job.Status.FINISHED:
            return "STATUS_EXPORTED"
        elif obj.status == Job.Status.FAILED:
            return "STATUS_ERROR"
        else:
            return "STATUS_ERROR"

    class Meta:
        model = PackageJob
        fields = ("status", "layers", "output")


class JobMixin:
    project_id = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all())

    def to_internal_value(self, data):
        internal_data = super().to_internal_value(data)
        internal_data["created_by"] = self.context["request"].user
        internal_data["project"] = Project.objects.get(pk=data.get("project_id"))

        return internal_data

    def get_lastest_not_finished_job(self) -> Job | None:
        ModelClass: Job = self.Meta.model  # noqa: N806
        last_active_job = (
            ModelClass.objects.unfinished()
            .filter(
                project=self.initial_data.get("project_id"),  # type: ignore
            )
            .only("id")
            .order_by("-started_at", "-created_at")
            .last()
        )

        return last_active_job

    class Meta:
        model = Job
        fields = (
            "id",
            "created_at",
            "created_by",
            "finished_at",
            "project_id",
            "started_at",
            "status",
            "type",
            "updated_at",
            "feedback",
            "output",
        )

        read_only_fields = (
            "id",
            "created_at",
            "created_by",
            "finished_at",
            "started_at",
            "status",
            "updated_at",
            "feedback",
            "output",
        )


class PackageJobSerializer(JobMixin, serializers.ModelSerializer):
    def get_lastest_not_finished_job(self) -> Job | None:
        job = super().get_lastest_not_finished_job()

        if job:
            return job

        internal_value = self.to_internal_value(self.initial_data)

        if not internal_value["project"].has_the_qgis_file:
            raise exceptions.NoQGISProjectError()

        return None

    class Meta(JobMixin.Meta):
        model = PackageJob
        allow_parallel_jobs = False


class ApplyJobSerializer(JobMixin, serializers.ModelSerializer):
    class Meta(JobMixin.Meta):
        model = ApplyJob
        allow_parallel_jobs = True


class ProcessProjectfileJobSerializer(JobMixin, serializers.ModelSerializer):
    class Meta(JobMixin.Meta):
        model = ProcessProjectfileJob
        allow_parallel_jobs = True


class CreateProjectJobSerializer(JobMixin, serializers.ModelSerializer):
    class Meta(JobMixin.Meta):
        model = Job
        allow_parallel_jobs = True


class JobSerializer(serializers.ModelSerializer):
    def get_lastest_not_finished_job(self):
        return None

    def get_fields(self, *args, **kwargs):
        fields = super().get_fields(*args, **kwargs)
        request = self.context.get("request")

        if request and "job_id" not in request.parser_context.get("kwargs", {}):
            fields.pop("output", None)
            fields.pop("feedback", None)
            fields.pop("layers", None)

        return fields

    class Meta:
        model = Job
        fields = (
            "id",
            "created_at",
            "created_by",
            "finished_at",
            "project_id",
            "started_at",
            "status",
            "type",
            "updated_at",
            "feedback",
            "output",
        )
        read_only_fields = (
            "id",
            "created_at",
            "created_by",
            "finished_at",
            "started_at",
            "status",
            "updated_at",
            "feedback",
            "output",
        )
        order_by = "-created_at"
        allow_parallel_jobs = True


class LatestPackageSerializer(serializers.Serializer):
    """NOTE not used for actual serialization, but for documentation suing Django Spectacular."""

    files = serializers.ListSerializer(child=FileWithVersionsSerializer())
    layers = serializers.JSONField()
    status = serializers.ChoiceField(Job.Status)
    package_id = serializers.UUIDField()
    packaged_at = serializers.DateTimeField()
    data_last_updated_at = serializers.DateTimeField()


class TeamSerializer(serializers.ModelSerializer):
    organization = serializers.StringRelatedField(source="team_organization")
    team = serializers.CharField(required=True, allow_blank=False, source="username")
    members = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = ("team", "organization", "members")

    def to_representation(self, instance: Team) -> dict[str, Any]:
        representation = super().to_representation(instance)
        representation["team"] = instance.teamname

        return representation

    def get_members(self, obj: Team) -> list[str]:
        return [
            m["member__username"]
            for m in TeamMember.objects.filter(
                team=obj,
            ).values("member__username")
        ]


class TeamMemberSerializer(serializers.ModelSerializer):
    member = serializers.CharField()

    def to_internal_value(self, data: dict[str, Any]) -> dict[str, Any]:
        validated_data = super().to_internal_value(data)
        email_or_username: str = data["member"]

        try:
            existing_user = User.objects.fast_search(email_or_username)

            if TeamMember.objects.filter(member=existing_user):
                raise serializers.ValidationError(
                    {
                        "member": _('Team member "{}" already exists.').format(
                            email_or_username
                        )
                    }
                )

            validated_data["member"] = existing_user

        except User.DoesNotExist:
            raise serializers.ValidationError(
                {"member": _('User "{}" does not exists.').format(email_or_username)}
            )

        return validated_data

    class Meta:
        model = TeamMember
        fields = ("member",)


class WhitelabelSerializer(serializers.Serializer):
    site_title = serializers.CharField(help_text="The title of the site.")
    logo_navbar = serializers.URLField(help_text="The URL of the navigation bar logo.")
    logo_main = serializers.URLField(help_text="The URL of the main logo.")
    favicon = serializers.URLField(help_text="The URL of the favicon.")

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        if request:
            for key in ("logo_navbar", "logo_main", "favicon"):
                value = data.get(key)
                if value:
                    data[key] = request.build_absolute_uri(static(value))

        return data


class AuthProviderSerializer(serializers.Serializer):
    type = serializers.CharField(help_text="Provider type: 'credentials' or 'oauth2'.")
    id = serializers.CharField(help_text="Provider identifier.")
    name = serializers.CharField(help_text="Human-readable provider name.")
    grant_flow = serializers.IntegerField(required=False)
    scope = serializers.CharField(required=False)
    pkce_enabled = serializers.BooleanField(required=False)
    token_url = serializers.CharField(required=False)
    refresh_token_url = serializers.CharField(required=False)
    request_url = serializers.CharField(required=False)
    redirect_host = serializers.CharField(required=False)
    redirect_port = serializers.IntegerField(required=False)
    redirect_url = serializers.CharField(required=False, allow_blank=True)
    client_id = serializers.CharField(required=False)
    extra_tokens = serializers.DictField(required=False)
    idp_id_header = serializers.CharField(required=False)
    styles = serializers.DictField(required=False)


class ServerInfoSerializer(serializers.Serializer):
    version = serializers.CharField()
    whitelabel = WhitelabelSerializer()
    auth_providers = AuthProviderSerializer(many=True, required=False, default=list)
    signup_url = serializers.URLField(allow_null=True, required=False)
    signup_mode = serializers.CharField()
