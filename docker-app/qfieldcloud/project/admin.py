from typing import TYPE_CHECKING, Any, cast

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.files.storage import storages
from django.db.models import F, Func, OuterRef, QuerySet, Subquery
from django.forms import fields, widgets
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.safestring import SafeText
from django.utils.translation import gettext_lazy as _
from unfold.contrib.filters.admin import RadioFilter
from unfold.decorators import action, display
from unfold.sections import TableSection
from unfold.widgets import (
    SELECT_CLASSES,
    UnfoldAdminSelectWidget,
)

if TYPE_CHECKING:
    from django_stubs_ext import StrOrPromise

from qfieldcloud.core.admin import (
    QfcBaseModelForm,
    QfcStackedInline,
    QfcTabularInline,
    QFieldCloudModelAdmin,
    SecretInlineBase,
    format_text,
    model_admin_url,
    qfc_admin_site,
    redirect_to_add_secret,
    redirect_to_changelist,
)
from qfieldcloud.core.models import ProcessProjectfileJob, ProjectCollaborator, User
from qfieldcloud.core.utils import get_file_storage_choices
from qfieldcloud.core.utils2 import jobs
from qfieldcloud.filestorage.backend import QfcS3Boto3Storage
from qfieldcloud.filestorage.models import File
from qfieldcloud.project.enums import LayerErrorCode, ProtectedTagName, TagKind
from qfieldcloud.project.models import (
    SHARED_DATASETS_PROJECT_NAME,
    Project,
    ProjectSeed,
    QgisLayer,
    QgisLayerField,
    QgisProject,
    Tag,
)
from qfieldcloud.project.utils.tags_utils import (
    set_project_tags,
    validate_and_clean_tag_names,
)
from qfieldcloud.project.widgets import TagsWidget


class ProjectFilesWidget(widgets.Input):
    template_name = "admin/project_files_widget.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["select_classes"] = " ".join(SELECT_CLASSES)

        return context


class OwnerTypeFilter(admin.SimpleListFilter):
    title = _("owner type")
    parameter_name = "owner_type"

    def lookups(self, request, model_admin):
        return [(User.Type.PERSON, "Person"), (User.Type.ORGANIZATION, "Organization")]

    def queryset(self, request, queryset):
        value = self.value()

        if value is None:
            return queryset

        return queryset.filter(owner__type=value)


class ProjectCollaboratorInline(QfcTabularInline):
    model = ProjectCollaborator
    tab = True

    extra = 0

    readonly_fields = (
        "created_by",
        "updated_by",
        "created_at",
        "updated_at",
    )

    autocomplete_fields = ("collaborator",)


class UserProjectCollaboratorInline(QfcTabularInline):
    model = ProjectCollaborator
    tab = True
    extra = 0

    def has_add_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type == User.Type.PERSON

    def has_direct_delete_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type == User.Type.PERSON

    def has_change_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type == User.Type.PERSON


class ProjectSeedInline(QfcStackedInline):
    model = ProjectSeed
    tab = True
    extra = 1
    has_direct_delete_permission = False
    fk_name = "project"

    autocomplete_fields = ("clone_from_project",)

    fields = (
        "extent",
        "clone_from_project",
        "xlsform_file",
        "json2qgis_file",
        "settings__pre",
    )

    readonly_fields = (
        "extent",
        "clone_from_project",
        "settings__pre",
    )

    def settings__pre(self, instance: ProjectSeed) -> SafeText:
        return format_text(instance.settings, "json")

    def has_add_permission(self, request: HttpRequest, obj: Any | None = ...) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Any | None = ...
    ) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Any | None = ...
    ) -> bool:
        return False


class QgisLayerInline(QfcTabularInline):
    model = QgisLayer
    ordering = ("ordering",)
    show_title = False

    fields = (
        "name__link",
        "layer_type",
        "geom_type",
        "is_readonly",
        "is_valid",
        "error_code__display",
    )
    readonly_fields = fields

    @admin.display(description=_("Name"))
    def name__link(self, instance: QgisLayer) -> SafeText:
        return model_admin_url(instance, instance.name)

    @admin.display(description=_("Error"))
    def error_code__display(self, instance: QgisLayer) -> str:
        if instance.error_code == LayerErrorCode.NO_ERROR:
            return "-"

        return instance.get_error_code_display()

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class QgisProjectInline(QfcStackedInline):
    model = QgisProject
    tab = True
    extra = 0
    has_direct_delete_permission = False
    fk_name = "project"
    inlines = (QgisLayerInline,)

    fields = (
        "name",
        "qgis_version",
        "crs",
        "extent",
        "area_of_interest",
        "background_color",
        "custom_properties__pre",
    )
    readonly_fields = fields

    @admin.display(description=_("Custom properties"))
    def custom_properties__pre(self, instance: QgisProject) -> SafeText:
        return format_text(instance.custom_properties, "json")

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class QgisLayerFieldInline(QfcTabularInline):
    model = QgisLayerField
    tab = True
    ordering = ("ordering",)
    show_title = False

    fields = (
        "name__link",
        "type_display",
        "alias",
        "comment",
    )
    readonly_fields = fields

    @admin.display(description=_("Name"))
    def name__link(self, instance: QgisLayerField) -> SafeText:
        return model_admin_url(instance, instance.name)

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class QgisLayerFieldsSection(TableSection):
    verbose_name = _("Fields")
    related_name = "fields"
    fields = (
        "name__link",
        "type_display",
        "alias",
        "comment",
    )

    @admin.display(description=_("Name"))
    def name__link(self, instance: QgisLayerField) -> SafeText:
        return model_admin_url(instance, instance.name)


class LayerAdmin(QFieldCloudModelAdmin):
    has_direct_delete_permission = False
    inlines = (QgisLayerFieldInline,)
    list_sections = (QgisLayerFieldsSection,)

    OWNER_LOOKUP = "qgis_project__project__owner"

    list_display = (
        "name",
        "qgis_project__link",
        "owner__link",
        "ordering",
        "layer_type",
        "geom_type",
        "is_valid",
        "error_code",
    )
    list_filter = (
        "layer_type",
        "geom_type",
        "is_valid",
        "is_localized",
        "error_code",
        (OWNER_LOOKUP, admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "name__icontains",
        "qgis_project__name__icontains",
        "qgis_project__project__id__iexact",
    )
    ordering = ("qgis_project", "ordering")
    list_select_related = (OWNER_LOOKUP,)

    fields = (
        "qgis_project__link",
        "qgis_layer_id",
        "name",
        "ordering",
        "crs",
        "geom_type",
        "wkb_type_name",
        "layer_type",
        "provider_name",
        "datasource",
        "file_name",
        "is_valid",
        "is_localized",
        "is_readonly",
        "error_code",
        "error_summary",
        "error_message",
        "provider_error_summary",
        "provider_error_message",
        "qfs_settings__pre",
        "created_at",
        "updated_at",
    )
    readonly_fields = fields

    @admin.display(description=_("QGIS project"))
    def qgis_project__link(self, instance: QgisLayer) -> SafeText:
        return model_admin_url(
            instance.qgis_project.project, instance.qgis_project.name
        )

    @admin.display(description=_("Owner"), ordering=OWNER_LOOKUP)
    def owner__link(self, instance: QgisLayer) -> SafeText:
        return model_admin_url(instance.qgis_project.project.owner)

    @admin.display(description=_("QFieldSync settings"))
    def qfs_settings__pre(self, instance: QgisLayer) -> SafeText:
        return format_text(instance.qfs_settings, "json")

    def get_queryset(self, request: HttpRequest) -> QuerySet[QgisLayer]:
        # `QgisLayerFieldsSection` reads `fields` of every changelist row.
        return super().get_queryset(request).prefetch_related("fields")

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


class LayerFieldAdmin(QFieldCloudModelAdmin):
    has_direct_delete_permission = False

    OWNER_LOOKUP = "layer__qgis_project__project__owner"

    list_display = (
        "name",
        "layer__link",
        "project__link",
        "owner__link",
        "ordering",
        "type",
        "type_display",
        "is_not_null_strength",
        "is_unique_strength",
    )
    list_filter = (
        "type",
        "type_display",
        "is_not_null_strength",
        "is_unique_strength",
        (OWNER_LOOKUP, admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "name__icontains",
        "layer__name__icontains",
        "layer__qgis_project__project__name__icontains",
    )
    ordering = ("layer", "ordering")
    list_select_related = (OWNER_LOOKUP,)

    fields = (
        "project__link",
        "layer__link",
        "name",
        "ordering",
        "alias",
        "comment",
        "type",
        "type_display",
        "length",
        "precision",
        "is_not_null_strength",
        "constraint_expression",
        "constraint_expression_description",
        "constraint_expression_strength",
        "is_unique_strength",
        "default_value",
        "set_default_value_on_update",
        "widget_type",
        "widget_config__pre",
    )
    readonly_fields = fields

    @admin.display(description=_("Layer"))
    def layer__link(self, instance: QgisLayerField) -> SafeText:
        return model_admin_url(instance.layer, instance.layer.name)

    @admin.display(description=_("Project"))
    def project__link(self, instance: QgisLayerField) -> SafeText:
        project = instance.layer.qgis_project.project
        return model_admin_url(project, project.name)

    @admin.display(description=_("Owner"), ordering=OWNER_LOOKUP)
    def owner__link(self, instance: QgisLayerField) -> SafeText:
        return model_admin_url(instance.layer.qgis_project.project.owner)

    @admin.display(description=_("Widget config"))
    def widget_config__pre(self, instance: QgisLayerField) -> SafeText:
        return format_text(instance.widget_config, "json")

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


class ProjectForm(QfcBaseModelForm):
    project_files = fields.CharField(
        disabled=True, required=False, widget=ProjectFilesWidget
    )
    tag_names = forms.MultipleChoiceField(
        label=_("Tags"),
        required=False,
        widget=TagsWidget,
        help_text=_("Select a tag or type a new one."),
    )

    class Meta:
        model = Project
        fields = "__all__"  # required for Django 3.x

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._init_tag_names_field()

        self.fields["file_storage"] = forms.ChoiceField(
            choices=get_file_storage_choices(),
            required=True,
            widget=UnfoldAdminSelectWidget(),
        )
        if File.objects.filter(project=self.instance).exists():
            self.fields["file_storage"].disabled = True

        self.fields["attachments_file_storage"] = forms.ChoiceField(
            choices=get_file_storage_choices(),
            required=True,
            widget=UnfoldAdminSelectWidget(),
        )
        if self.instance.has_attachments_files:
            self.fields["attachments_file_storage"].disabled = True
            self.fields["are_attachments_versioned"].disabled = True

    def clean_are_attachments_versioned(self):
        value = self.cleaned_data["are_attachments_versioned"]

        if value:
            return value

        # attachments can not be unversioned if attachments are stored on S3.
        attachment_storage_value = self.cleaned_data["attachments_file_storage"]
        attachment_storage = storages[attachment_storage_value]

        if isinstance(attachment_storage, QfcS3Boto3Storage):
            raise ValidationError(
                _(
                    "The '{}' attachments file storage is not compatible with unversioned attachment files."
                ).format(attachment_storage_value)
            )

        return value

    def _init_tag_names_field(self) -> None:
        """Set the list of tags as available choices in the project create/edit form in the admin.

        When creating a new project in the admin, we don't know who is going to be the owner,
        therefore we can only offer the public tags as choices. For already created projects the
        choices include all the tags for the account.
        """
        tag_names_field = cast("forms.MultipleChoiceField", self.fields["tag_names"])

        # Newly created projects don't have an owner yet, so we can only suggest the public tags.
        # TODO @suricactus: potential performance issue once we have very long lists of available tags,
        # consider dynamically loading the tag list.
        if self.instance.owner_id:
            available_tags_qs = Tag.objects.available_for(self.instance.owner_id)
        else:
            available_tags_qs = Tag.objects.public()

        # `tag_names` is not a model field, so the `ModelForm` doesn't fill it from the instance.
        self.initial["tag_names"] = list(
            self.instance.tags.values_list("name", flat=True)
        )

        choices = {}

        for name in available_tags_qs.values_list("name", flat=True):
            choices[name] = name

        # New tags typed in the select aren't available tags yet. Adding them makes them
        # valid choices, and keeps them selected when the form shows errors.
        for name in self["tag_names"].data:
            choices[name] = name

        tag_names_field.choices = choices

    def clean_tag_names(self) -> list[str]:
        return validate_and_clean_tag_names(self.cleaned_data["tag_names"])

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get("name")

        if name and name.lower() == SHARED_DATASETS_PROJECT_NAME:
            if (
                self.instance.pk
                and self.instance.name.lower() == SHARED_DATASETS_PROJECT_NAME
            ):
                pass

            elif self.instance.has_the_qgis_file:
                raise ValidationError(
                    _(
                        "Cannot rename project to '{}' because it contains a QGIS project file."
                    ).format(name)
                )

        return cleaned_data


class ProjectAdmin(QFieldCloudModelAdmin):
    form = ProjectForm
    list_display = (
        "id",
        "name",
        "owner",
        "created_by",
        "is_public",
        "description",
        "created_at",
        "updated_at",
    )
    list_filter = (
        "is_public",
        "created_at",
        "updated_at",
        OwnerTypeFilter,
    )
    fields = (
        "id",
        "project_type",
        "name",
        "description",
        "tag_names",
        "is_public",
        "public_collaborator_role",
        "owner",
        "created_by",
        "status",
        "status_code",
        "the_qgis_file",
        "qgis_version",
        "overwrite_conflicts",
        "unique_constraint_delta_behavior",
        "has_restricted_projectfiles",
        "file_storage_bytes",
        "storage_keep_versions",
        "packaging_offliner",
        "created_at",
        "updated_at",
        "data_last_updated_at",
        "restricted_data_last_updated_at",
        "data_last_packaged_at",
        "is_featured",
        "file_storage",
        "attachments_file_storage",
        "are_attachments_versioned",
        "is_attachment_download_on_demand",
        "project_files",
    )
    # the public collaborator role only takes effect on public projects
    conditional_fields = {
        "public_collaborator_role": "is_public == true",
    }
    readonly_fields = (
        "id",
        "created_by",
        "status",
        "status_code",
        "file_storage_bytes",
        "created_at",
        "updated_at",
        "data_last_updated_at",
        "restricted_data_last_updated_at",
        "data_last_packaged_at",
        "the_qgis_file",
        "qgis_version",
    )
    inlines = (
        ProjectSeedInline,
        SecretInlineBase,
        ProjectCollaboratorInline,
        QgisProjectInline,
    )
    search_fields = (
        "id",
        "name__icontains",
        "owner__username__iexact",
    )
    autocomplete_fields = ("owner",)

    ordering = ("-updated_at",)

    actions_detail = (
        {
            "title": _("Actions"),
            "icon": "bolt",
            "items": [
                "run_process_projectfile_job",
                "add_secret",
            ],
        },
        {
            "title": _("Related"),
            "icon": "link",
            "items": [
                "related_jobs",
                "related_layers",
                "related_faulty_deltafiles",
            ],
        },
    )

    search_parser_config = {
        "owner": {
            "filter": "owner__username__iexact",
        },
        "collaborator": {
            "filter": "user_roles__user__username__iexact",
            "extra_filters": {
                "is_public": False,
            },
        },
    }

    def get_form(self, *args, **kwargs):
        help_texts = {
            "file_storage_bytes": _(
                "This value represents the total size of the project in bytes, including the space taken by the stored file versions."
            )
        }
        kwargs.update({"help_texts": help_texts})
        return super().get_form(*args, **kwargs)

    def project_files(self, instance):
        return instance.pk

    def save_formset(self, request, form, formset, change):
        for form_obj in formset:
            if isinstance(form_obj.instance, ProjectCollaborator):
                # add created_by only if it's a newly created collaborator
                if form_obj.instance.id is None:
                    form_obj.instance.created_by = request.user

                form_obj.instance.updated_by = request.user

        super().save_formset(request, form, formset, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)

        # Set the project tags after the project and its related objects are saved.
        set_project_tags(form.instance, form.cleaned_data["tag_names"])

    def has_add_secret_permission(
        self, request: HttpRequest, object_id: str | None = None
    ) -> bool:
        return request.user.has_perm("core.add_secret")  # type: ignore[union-attr]

    @action(
        description=_("Add secret"),
        url_path="add-secret",
        icon="key",
        permissions=["add_secret"],
    )
    def add_secret(self, request: HttpRequest, object_id: str) -> HttpResponse:
        return redirect_to_add_secret("project", object_id)

    @action(
        description=_("Run process projectfile job"),
        url_path="run-process-projectfile-job",
        icon="play_arrow",
    )
    def run_process_projectfile_job(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        project = Project.objects.get(pk=object_id)
        jobs.queue_job(project, ProcessProjectfileJob)
        return HttpResponseRedirect(
            reverse("admin:project_project_change", args=[object_id])
        )

    @action(
        description=_("Project jobs"),
        url_path="related-jobs",
        icon="work_history",
    )
    def related_jobs(self, request: HttpRequest, object_id: str) -> HttpResponse:
        return redirect_to_changelist("admin:core_job_changelist", object_id)

    @action(
        description=_("Project layers"),
        url_path="related-layers",
        icon="layers",
    )
    def related_layers(self, request: HttpRequest, object_id: str) -> HttpResponse:
        return redirect_to_changelist("admin:project_qgislayer_changelist", object_id)

    @action(
        description=_("Faulty deltafiles"),
        url_path="related-faulty-deltafiles",
        icon="report",
    )
    def related_faulty_deltafiles(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        return redirect_to_changelist(
            "admin:delta_faultydeltafile_changelist", object_id
        )


class TagKindFilter(RadioFilter):
    """Filter tags by kind: protected, public or private tags."""

    title = _("kind")
    parameter_name = "kind"

    def lookups(self, request, model_admin):
        return TagKind.choices

    def queryset(self, request, queryset):
        value = self.value()

        if value == TagKind.PROTECTED:
            return queryset.protected()

        if value == TagKind.PUBLIC:
            return queryset.public().exclude(name__in=ProtectedTagName.values)

        if value == TagKind.PRIVATE:
            return queryset.private()

        return queryset


class TagAdmin(QFieldCloudModelAdmin):
    list_display = (
        "name",
        "kind",
        "owner",
        "projects_count",
        "created_at",
    )
    list_filter = (TagKindFilter,)
    list_filter_submit = True
    search_fields = (
        "name__icontains",
        "owner__username__iexact",
    )
    fields = (
        "name",
        "owner",
        "created_at",
    )
    readonly_fields = ("created_at",)
    autocomplete_fields = ("owner",)
    list_select_related = ("owner",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Tag]:
        # Projects are counted only for the tags on the page
        projects_count_qs = (
            Project.tags.through.objects.filter(tag_id=OuterRef("pk"))
            .annotate(count=Func(F("pk"), function="COUNT"))
            .values("count")
        )

        return (
            super()
            .get_queryset(request)
            .with_tag_kind()
            .annotate(projects_count=Subquery(projects_count_qs))
        )

    # Protected tags are only viewable, because code relies on their names.
    def has_change_permission(
        self, request: HttpRequest, obj: Tag | None = None
    ) -> bool:
        if obj is not None and obj.is_protected:
            return False

        return super().has_change_permission(request, obj)

    def has_delete_permission(
        self, request: HttpRequest, obj: Tag | None = None
    ) -> bool:
        if obj is not None and obj.is_protected:
            return False

        return super().has_delete_permission(request, obj)

    @display(description=_("Projects"))
    def projects_count(self, instance: Tag) -> int:
        return instance.projects_count  # type: ignore[attr-defined]

    # Public tags first, they have no owner.
    @display(
        description=_("Kind"),
        ordering=F("owner").asc(nulls_first=True),
        label={
            TagKind.PROTECTED: "warning",
            TagKind.PUBLIC: "info",
            TagKind.PRIVATE: "default",
        },
    )
    def kind(self, instance: Tag) -> "tuple[str, StrOrPromise]":
        kind = TagKind(instance.kind)  # type: ignore[attr-defined]

        return kind, kind.label


qfc_admin_site.register(Project, ProjectAdmin)
qfc_admin_site.register(QgisLayer, LayerAdmin)
qfc_admin_site.register(QgisLayerField, LayerFieldAdmin)
qfc_admin_site.register(Tag, TagAdmin)
