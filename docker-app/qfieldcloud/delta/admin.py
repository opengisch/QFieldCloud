import time
from os.path import basename

from django.contrib import admin, messages
from django.db.models import Q, QuerySet
from django.db.models.fields.json import JSONField
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from unfold.decorators import action

from qfieldcloud.core.admin import (
    PrettyJSONWidget,
    QfcTabularInline,
    QFieldCloudModelAdmin,
    format_text,
    model_admin_url,
    qfc_admin_site,
)
from qfieldcloud.core.models import ApplyJob, ApplyJobDelta
from qfieldcloud.core.utils2 import jobs
from qfieldcloud.delta.models import Delta, FaultyDeltaFile
from qfieldcloud.delta.utils import generate_deltafile


# Used in `JobAdmin` for `ApplyDeltaJob` records
class DeltaInline(QfcTabularInline):
    model = ApplyJob.deltas_to_apply.through
    tab = True

    fields = (
        "delta",
        "status",
    )
    has_direct_delete_permission = False

    def has_add_permission(self, request, obj):
        return False


class ApplyJobDeltaInline(QfcTabularInline):
    model = ApplyJobDelta
    tab = True

    readonly_fields = (
        "job_id",
        "status",
        "output__pre",
    )

    fields = (
        "job_id",
        "status",
        "output__pre",
    )
    has_direct_delete_permission = False

    def job_id(self, instance):
        return model_admin_url(instance.apply_job)

    def output__pre(self, instance):
        return format_text(instance.output, "json")

    def has_add_permission(self, request, obj):
        return False


class IsFinalizedDeltaJobFilter(admin.SimpleListFilter):
    title = _("finalized delta job")
    parameter_name = "finalized"

    def lookups(self, request, model_admin):
        return (
            ("finalized", _("finalized")),
            ("not finalized", _("not finalized")),
        )

    def queryset(self, request, queryset) -> QuerySet:
        value = self.value()

        if value is None:
            return queryset

        not_finalized = Q(last_status=Delta.Status.PENDING) | Q(
            last_status=Delta.Status.STARTED
        )

        if value == "not finalized":
            return queryset.filter(not_finalized)
        elif value == "finalized":
            return queryset.filter(~not_finalized)
        else:
            raise NotImplementedError(
                f"Unknown filter: {value} (was expecting 'finalized' or 'not finalized')"
            )


class DeltaAdmin(QFieldCloudModelAdmin):
    list_display = (
        "id",
        "deltafile_id",
        "project",
        "last_status",
        "created_by",
        "created_at",
        "updated_at",
    )
    list_filter = ("last_status", "updated_at", IsFinalizedDeltaJobFilter)

    actions = (
        "set_status_pending",
        "set_status_ignored",
        "set_status_unpermitted",
        "download_deltafile",
    )

    readonly_fields = (
        "project",
        "deltafile_id",
        "last_feedback__pre",
        "last_modified_pk",
        "created_by",
        "created_at",
        "updated_at",
        "old_geom_truncated",
        "new_geom_truncated",
    )
    fields = (
        "project",
        "deltafile_id",
        "last_status",
        "created_by",
        "created_at",
        "updated_at",
        "content",
        "last_feedback__pre",
        "last_modified_pk",
        "old_geom_truncated",
        "new_geom_truncated",
    )
    search_fields = (
        "project__name__iexact",
        "project__owner__username__iexact",
        "last_feedback__icontains",
        "deltafile_id__startswith",
        "id",
    )
    ordering = ("-updated_at",)

    inlines = [
        ApplyJobDeltaInline,
    ]

    formfield_overrides = {JSONField: {"widget": PrettyJSONWidget}}

    actions_detail = ("apply_delta",)

    search_parser_config = {
        "created_by": {
            "filter": "created_by__username__iexact",
        },
    }

    def old_geom_truncated(self, instance):
        return self.geom_truncated(instance.old_geom)

    def new_geom_truncated(self, instance):
        return self.geom_truncated(instance.new_geom)

    # Show geometries only truncated as they are fully shown in content
    def geom_truncated(self, geom):
        if geom:
            return f"{str(geom)[:70]} ..."
        else:
            return "-"

    # This will disable add functionality

    def has_add_permission(self, request):
        return False

    def last_feedback__pre(self, instance):
        return format_text(instance.last_feedback, "json")

    def set_status_pending(self, request, queryset):
        queryset.update(last_status=Delta.Status.PENDING)

    def set_status_ignored(self, request, queryset):
        queryset.update(last_status=Delta.Status.IGNORED)

    def set_status_unpermitted(self, request, queryset):
        queryset.update(last_status=Delta.Status.UNPERMITTED)

    @action(description=_("Apply delta"), url_path="apply-delta", icon="play_arrow")
    def apply_delta(self, request: HttpRequest, object_id: str) -> HttpResponse:
        delta = get_object_or_404(self.get_queryset(request), pk=object_id)
        redirect_url = reverse("admin:delta_delta_change", args=[object_id])

        if not delta.project.has_the_qgis_file:
            self.message_user(request, "Missing project file", level=messages.ERROR)
            return HttpResponseRedirect(redirect_url)

        if not jobs.apply_deltas(
            delta.project,
            request.user,
            delta.project.the_qgis_file_name,
            delta.project.overwrite_conflicts,
            delta_ids=[str(delta.id)],
        ):
            self.message_user(
                request,
                "No deltas to apply. The delta is likely not in PENDING status, "
                "is already part of a running apply job, or the project owner is not allowed to create jobs.",
                level=messages.ERROR,
            )
            return HttpResponseRedirect(redirect_url)

        self.message_user(request, "Delta application started")

        # we need to sleep 1 second, just to make sure the apply delta started
        time.sleep(1)

        return HttpResponseRedirect(redirect_url)

    @admin.action(description="Download deltas as deltafile")
    def download_deltafile(self, request, queryset: QuerySet) -> HttpResponse | None:
        if queryset.values_list("project_id").distinct().count() != 1:
            messages.error(request, "Selected deltas must be part of the same project!")
            return None

        project_id = queryset[0].project_id
        deltas_qs = queryset.values_list("content", flat=True)
        deltafile = generate_deltafile(deltas_qs, project_id)

        return JsonResponse(
            deltafile,
            content_type="application/json",
            headers={
                "Content-Disposition": f"attachment; filename=deltas_{project_id}.json"
            },
            json_dumps_params={
                "indent": 2,
                "sort_keys": True,
            },
        )


class FaultyDeltaFilesAdmin(QFieldCloudModelAdmin):
    list_display = (
        "id",
        "created_at",
        "project",
        "short_file_link",
        "user_agent",
    )

    list_filter = ("created_at",)

    list_select_related = ("project", "project__owner")

    search_fields = (
        "project__id__iexact",
        "project__name__icontains",
        "project__owner__username__icontains",
    )

    readonly_fields = (
        "id",
        "project",
        "created_at",
        "deltafile",
        "deltafile_id",
        "user_agent",
        "traceback__pre",
    )

    exclude = ("traceback",)

    search_parser_config = {
        "owner": {
            "filter": "project__owner__username__iexact",
        },
    }

    def traceback__pre(self, instance) -> str:
        return format_text(instance.traceback, "text")

    @admin.display(description=_("Faulty deltafile"))
    def short_file_link(self, obj: FaultyDeltaFile) -> str:
        """Shorten storage path to make list view less unwieldy."""
        if obj.deltafile:
            filename = basename(obj.deltafile.name)
            return format_html(
                '<a href="{}" target="_blank" class="text-link">{}</a>',
                obj.deltafile.url,
                filename,
            )

        return "-"


qfc_admin_site.register(Delta, DeltaAdmin)
qfc_admin_site.register(FaultyDeltaFile, FaultyDeltaFilesAdmin)
