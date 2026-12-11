import csv
import json
import time
from collections import namedtuple
from collections.abc import Generator, Iterable
from datetime import datetime, timezone
from itertools import chain
from os.path import basename
from typing import Any, Literal

from allauth.account.admin import EmailAddressAdmin as EmailAddressAdminBase
from allauth.account.forms import EmailAwarePasswordResetTokenGenerator
from allauth.account.models import EmailAddress
from allauth.account.utils import user_pk_to_url_str
from allauth.socialaccount.admin import SocialAccountAdmin as SocialAccountAdminBase
from allauth.socialaccount.admin import SocialAppAdmin as SocialAppAdminBase
from allauth.socialaccount.admin import SocialTokenAdmin as SocialTokenAdminBase
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialToken
from auditlog.admin import LogEntryAdmin as BaseLogEntryAdmin
from auditlog.models import ContentType, LogEntry
from axes.admin import AccessAttemptAdmin as AccessAttemptAdminBase
from axes.admin import AccessFailureLogAdmin as AccessFailureLogAdminBase
from axes.admin import AccessLogAdmin as AccessLogAdminBase
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from constance.admin import Config, ConstanceAdmin
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.templatetags.admin_urls import admin_urlname
from django.contrib.auth.models import Group
from django.contrib.auth.views import logout_then_login, redirect_to_login
from django.contrib.sites.admin import SiteAdmin as SiteAdminBase
from django.contrib.sites.models import Site
from django.core.exceptions import (
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import models
from django.db.models import Q, QuerySet
from django.db.models.fields.json import JSONField
from django.db.models.functions import Concat, Lower
from django.forms import ModelForm, fields, widgets
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.http.response import Http404, HttpResponseRedirect, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render, resolve_url
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import escape, format_html
from django.utils.http import urlencode
from django.utils.safestring import SafeText
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django_cron.admin import CronJobLogAdmin as CronJobLogAdminBase
from django_cron.models import CronJobLock, CronJobLog
from invitations.admin import InvitationAdmin as InvitationAdminBase
from invitations.utils import get_invitation_model
from rest_framework.authtoken.models import TokenProxy
from unfold.admin import ModelAdmin, StackedInline, TabularInline
from unfold.contrib.filters.admin import MultipleDropdownFilter, RangeDateTimeFilter
from unfold.decorators import action
from unfold.forms import BaseDialogForm
from unfold.sites import UnfoldAdminSite
from unfold.views import ChangeList
from unfold.widgets import (
    UnfoldAdminEmailInputWidget,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminSelect2Widget,
    UnfoldAdminSelectMultipleWidget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextareaWidget,
    UnfoldAdminTextInputWidget,
    UnfoldAdminURLInputWidget,
    UnfoldBooleanSwitchWidget,
)

from qfieldcloud.core.admin_dashboards.base import (
    DashboardEntry,
    card_registry,
    get_dashboard_context,
)
from qfieldcloud.core.admin_dashboards.cards import (
    ActiveSignInsCard,
    NewJobsCard,
    NewProjectsCard,
    StorageCard,
)
from qfieldcloud.core.admin_dashboards.enums import (
    DEFAULT_DASHBOARD_PERIOD,
    DashboardPeriod,
)
from qfieldcloud.core.models import (
    ApplyJob,
    ApplyJobDelta,
    Delta,
    FaultyDeltaFile,
    Job,
    Organization,
    OrganizationMember,
    Person,
    Secret,
    Team,
    TeamMember,
    User,
    UserAccount,
    get_default_remaining_invitations,
)
from qfieldcloud.core.paginators import LargeTablePaginator
from qfieldcloud.core.utils2 import delta_utils, jobs, pg_service_file
from qfieldcloud.core.utils2.storage import format_storage_usage
from qfieldcloud.project.models import Project
from qfieldcloud.subscription.models import get_subscription_model


def get_admin_environment_title_prefix(request: HttpRequest) -> str:
    """Returns the browser tab title prefix of the admin, used by `UNFOLD["ENVIRONMENT_TITLE_PREFIX"]`.

    Production gets no prefix, so all other environments stand out in the browser tabs.
    """
    if settings.ENVIRONMENT == "production":
        return ""

    return f"{settings.ENVIRONMENT.capitalize()} |"


UNFOLD_WIDGET_BY_DJANGO_WIDGET: dict[type[widgets.Widget], type[widgets.Widget]] = {
    widgets.TextInput: UnfoldAdminTextInputWidget,
    widgets.NumberInput: UnfoldAdminIntegerFieldWidget,
    widgets.EmailInput: UnfoldAdminEmailInputWidget,
    widgets.URLInput: UnfoldAdminURLInputWidget,
    widgets.Textarea: UnfoldAdminTextareaWidget,
    widgets.CheckboxInput: UnfoldBooleanSwitchWidget,
    widgets.Select: UnfoldAdminSelectWidget,
    widgets.SelectMultiple: UnfoldAdminSelectMultipleWidget,
}


class QfcBaseModelForm(ModelForm):
    """Base model form of the admin, styles the fields declared by hand on the form.

    Unfold styles only the fields the admin builds from the model, the fields declared on the form keep Django's plain widgets.
    This form swaps every plain Django widget for the matching Unfold widget.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            django_widget = field.widget
            unfold_widget_class = UNFOLD_WIDGET_BY_DJANGO_WIDGET.get(
                type(django_widget)
            )

            if unfold_widget_class is None:
                continue

            unfold_widget = unfold_widget_class(attrs=dict(django_widget.attrs))

            for name, value in vars(django_widget).items():
                if name == "attrs":
                    continue

                setattr(unfold_widget, name, value)

            field.widget = unfold_widget


class QfcAdminSite(UnfoldAdminSite):
    site_header = _("QFieldCloud Admin")
    site_title = _("QFieldCloud Admin")
    index_title = _("QFieldCloud Admin")

    dashboard: list[DashboardEntry] = [
        DashboardEntry(ActiveSignInsCard),
        DashboardEntry(NewProjectsCard, cols=2, rows=2),
        DashboardEntry(NewJobsCard, cols=2, rows=2),
        DashboardEntry(StorageCard),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        # a little trick, to ensure that the `qfc_admin_site` has all the models registered on the Django's default admin site
        self._registry.update(admin.site._registry)

        for _model, model_admin in self._registry.items():
            model_admin.admin_site = self

    def index(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> TemplateResponse:
        """Shows the admin index, with the `dashboard` cards of the site and a period picker."""
        if extra_context is None:
            extra_context = {}

        refresh = request.user.is_superuser  # type: ignore[union-attr]
        extra_context.update(
            get_dashboard_context(request, self.dashboard, refresh=refresh)
        )

        return super().index(request, extra_context)

    def login(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Override the default Django admin login view to redirect to the Allauth's login view."""
        if request.method == "GET" and self.has_permission(request):
            # Already logged-in, redirect to admin index
            index_path = reverse("admin:index", current_app=self.name)
            return HttpResponseRedirect(index_path)

        # If the user is not authenticated, redirect to the accounts login page, but keep the query string that has the original request URL.
        return redirect_to_login(
            request.GET.get("next", ""), login_url=reverse(settings.LOGIN_URL)
        )

    def logout(  # type: ignore[override]
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Override the default Django admin logout view to redirect to the Allauth's logout view."""
        return logout_then_login(request)

    # TODO consider adding a logout view to redirect to the Allauth's logout view, but then we lose the nice template we have right now.

    def get_app_list(
        self, request: HttpRequest, app_label: str | None = None
    ) -> list[dict[str, Any]]:
        """Adds a "General" group with the global search link on top of the app list, shown in the sidebar and on the admin index.

        `UNFOLD["SIDEBAR"]["navigation"]` would hide the automatic app list behind "All applications", so add further admin-wide links here instead.
        """
        app_list = super().get_app_list(request, app_label)

        if app_label is not None:
            return app_list

        global_search_url = reverse("admin:global_search", current_app=self.name)
        app_list.insert(
            0,
            {
                "name": _("General"),
                "app_label": "general",
                "app_url": global_search_url,
                "has_module_perms": True,
                "models": [
                    {
                        "name": _("Global search"),
                        "object_name": "GlobalSearch",
                        "admin_url": global_search_url,
                        "add_url": None,
                        "view_only": True,
                        "perms": {"view": True},
                    },
                ],
            },
        )

        return app_list

    def get_urls(self):
        """Add custom admin URLs including the global search view."""
        urls = super().get_urls()
        custom_urls = [
            path(
                "global-search/",
                self.admin_view(self.global_search_view),
                name="global_search",
            ),
            path(
                "dashboards/refresh/",
                self.admin_view(self.refresh_dashboards_view),
                name="refresh_dashboards",
            ),
        ]
        return custom_urls + urls

    @method_decorator(require_POST)
    def refresh_dashboards_view(self, request: HttpRequest) -> HttpResponse:
        """Clears the cached dashboard stats, so the admin index recomputes them, and returns to the period the user was looking at."""
        if not request.user.is_superuser:  # type: ignore[union-attr]
            raise PermissionDenied

        card_registry.clear_cache()
        messages.success(request, _("Dashboards have been refreshed."))

        index_url = reverse("admin:index", current_app=self.name)

        try:
            period = DashboardPeriod(request.POST.get("period"))
        except ValueError:
            period = DEFAULT_DASHBOARD_PERIOD

        return HttpResponseRedirect(f"{index_url}?period={period}")

    def global_search_view(self, request: HttpRequest) -> HttpResponse:
        """Custom multi-model search view with exact username/email matching.

        Searches across Person, Organization, Project, and Subscription models
        using exact username or email matching. Results are paginated independently
        per model (except Person which is always unique).
        """
        query = request.GET.get("q", "").strip()

        results: dict[str, dict[str, Any]] = {}
        person_result: Person | None = None
        PAGE_SIZE = 5  # noqa: N806

        if query:
            # Validate query length
            if len(query) > 255:
                messages.error(request, _("Search query too long (max 255 characters)"))
                query = ""
            elif len(query) < 2:
                messages.warning(
                    request, _("Search query too short (min 2 characters)")
                )
                query = ""

            # Validate if the query is a valid email
            try:
                validate_email(query)
                is_email_search = True
            except ValidationError:
                is_email_search = False

            # Get the subscription model
            subscription_model = get_subscription_model()

            # Handle Person search separately
            if is_email_search:
                person_result = (
                    Person.objects.filter(email__iexact=query)
                    .only("username", "email", "first_name", "last_name", "date_joined")
                    .first()
                )
            else:
                person_result = (
                    Person.objects.filter(username__iexact=query)
                    .only("username", "email", "first_name", "last_name", "date_joined")
                    .first()
                )

            # Define what to search for each model and the filters to apply
            models_to_search: list[dict[str, Any]] = [
                {
                    "key": "organizations",
                    "model": Organization,
                    "email_filter": {"organization_owner__email__iexact": query},
                    "username_filter": {"organization_owner__username__iexact": query},
                    "select_related": ["organization_owner"],
                    "only_fields": [
                        "username",
                        "organization_owner__username",
                        "created_at",
                    ],
                    "page_param": Organization._meta.model_name + "_page",
                    "fields": [
                        ("username", "Username"),
                        ("organization_owner", "Owner"),
                        ("created_at", "Created At"),
                    ],
                },
                {
                    "key": "projects",
                    "model": Project,
                    "email_filter": {"owner__email__iexact": query},
                    "username_filter": {"owner__username__iexact": query},
                    "select_related": ["owner"],
                    "only_fields": [
                        "name",
                        "owner__username",
                        "is_public",
                        "created_at",
                    ],
                    "page_param": Project._meta.model_name + "_page",
                    "fields": [
                        ("name", "Name"),
                        ("owner", "Owner"),
                        ("is_public", "Public"),
                        ("created_at", "Created At"),
                    ],
                },
                {
                    "key": "subscriptions",
                    "model": subscription_model,
                    "email_filter": {"account__user__email__iexact": query},
                    "username_filter": {"account__user__username__iexact": query},
                    "select_related": ["account__user", "regular_plan"],
                    "only_fields": [
                        "id",
                        "account__user__username",
                        "regular_plan__display_name",
                        "status",
                        "active_since",
                    ],
                    "page_param": subscription_model._meta.model_name + "_page",
                    "fields": [
                        ("id", "ID"),
                        ("account__user", "User"),
                        ("regular_plan__display_name", "Plan Name"),
                        ("status", "Status"),
                        ("active_since", "Active Since"),
                    ],
                },
            ]

            # Search each model
            for config in models_to_search:
                # Build queryset
                filter_kwargs = config["username_filter"]

                if is_email_search:
                    filter_kwargs = config["email_filter"]

                qs: QuerySet = config["model"].objects.filter(**filter_kwargs)

                if config["select_related"]:
                    qs = qs.select_related(*config["select_related"])

                if config["only_fields"]:
                    qs = qs.only(*config["only_fields"])

                # Paginate
                page_num = request.GET.get(config["page_param"], 1)
                paginator = Paginator(qs, PAGE_SIZE)
                page_obj = paginator.get_page(page_num)

                # Store results
                model = config["model"]
                results[config["key"]] = {
                    "verbose_name_plural": model._meta.verbose_name_plural,
                    "model_name": model._meta.model_name,
                    "app_label": model._meta.app_label,
                    "page_param": config["page_param"],
                    "page_obj": page_obj,
                    "fields": config["fields"],
                }

        context = {
            **self.each_context(request),
            "title": "Global Search",
            "query": query,
            "person_result": person_result,
            "results": results,
        }

        return render(request, "admin/global_search.html", context)


qfc_admin_site = QfcAdminSite(name="qfc_admin_site")


class NoPkOrderChangeList(ChangeList):
    """DjangoAdmin ChangeList adds an ordering -pk to ensure 'deterministic ordering to all db backends'.

    This has a negative impact on performance and optimization.
    Therefore remove the extra ordering -pk if custom order fields are provided.
    """

    def get_ordering(self, request, queryset):
        order_fields = super().get_ordering(request, queryset)
        if len(order_fields) > 1 and "-pk" in order_fields:
            order_fields.remove("-pk")

        return order_fields


class ModelAdminNoPkOrderChangeListMixin:
    def get_changelist(self, request):
        return NoPkOrderChangeList


class DashboardChangeList(NoPkOrderChangeList):
    def get_filters_params(
        self, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Return the filters params, but remove the dashboard-specific params."""
        lookup_params = super().get_filters_params(params)
        lookup_params.pop("period", None)

        return lookup_params


class ModelAdminDashboardMixin:
    """Shows the `dashboard` cards and a period picker above the changelist.

    Attributes:
        dashboard: the cards above the list, if empty no dashboard is shown
    """

    dashboard: list[DashboardEntry] = []
    list_before_template = "admin/dashboards/changelist.html"

    def get_changelist(self, request, **kwargs):
        if self.dashboard:
            return DashboardChangeList

        return super().get_changelist(request, **kwargs)  # type: ignore[misc]

    def changelist_view(self, request, extra_context=None):
        if self.dashboard:
            if extra_context is None:
                extra_context = {}

            extra_context.update(get_dashboard_context(request, self.dashboard))

        return super().changelist_view(request, extra_context)  # type: ignore[misc]


class ModelAdminEstimateCountMixin:
    # Avoid repetitive counting large list views.
    # Instead use pg metadata estimate.
    paginator = LargeTablePaginator

    # Display '(Show all)' instead of '(<count>)' in search bar
    show_full_result_count = False

    # Overwrite the default Django configuration of 100
    list_per_page = settings.QFIELDCLOUD_ADMIN_LIST_PER_PAGE


class ModelAdminSearchParserMixin:
    """Mixin to add search parser to the model admin."""

    search_parser_config: dict[str, dict[str, Any]] | None = None

    def get_search_results(
        self, request: HttpRequest, queryset: QuerySet, search_term: str
    ) -> tuple[QuerySet, bool]:
        if self.search_parser_config:
            filters = search_parser(
                request,
                queryset,
                search_term,
                self.search_parser_config,
            )

            if filters:
                # Bypass standard search to avoid literal matching,
                # Return True to enable distinct to handle potential duplicates.
                return queryset.filter(**filters), True

        return super().get_search_results(request, queryset, search_term)  # type: ignore


class ModelAdminListDisplayAutoFkeyFields:
    """Automatically converts foreign keys to links to their corresponding foreign model. Useful for fields such as `created_by`."""

    model: type[models.Model]

    list_display_auto_fkey_fields: bool | Iterable[str] = True
    """
    List of fields to be automatically converted to links to their corresponding foreign model. Useful for fields such as `created_by`.


    When set to `True`, all foreign key fields in `list_display` will be automatically converted to links.
    When set to `False`, no fields will be automatically converted to links.
    When set to an iterable of field names, only those fields will be converted to links.
    """

    def get_list_display(self, request):
        list_display = super().get_list_display(request)  # type: ignore
        list_display_auto_fkey_fields = self._get_list_display_auto_fkey_fields()

        result = []
        for name in list_display:
            if name in list_display_auto_fkey_fields:
                result.append(self._make_fk_link(name))
            else:
                result.append(name)

        return result

    def _get_list_display_auto_fkey_fields(self) -> Iterable[str]:
        list_display_auto_fkey_fields = []

        if isinstance(self.list_display_auto_fkey_fields, bool):
            if self.list_display_auto_fkey_fields:
                for field in self.model._meta.get_fields():
                    if field.is_relation and field.many_to_one:
                        list_display_auto_fkey_fields.append(field.name)
        else:
            list_display_auto_fkey_fields = list(self.list_display_auto_fkey_fields)

        # Check if the configured field is actually a foreign key
        # TODO @suricactus: move the check if `list_display_auto_fkey_fields` consists only foreign keys on admin register time, rather than admin rendering time
        for field_name in list_display_auto_fkey_fields:
            field = self.model._meta.get_field(field_name)
            if not (field.is_relation and field.many_to_one):
                raise ImproperlyConfigured(
                    "The field '{}' is not a foreign key.".format(field.name)
                )

        return list_display_auto_fkey_fields

    def _make_fk_link(self, field_name):
        field = self.model._meta.get_field(field_name)

        def link(obj):
            related = getattr(obj, field_name)
            if related is None:
                return "-"

            return model_admin_url(related, related)

        link.short_description = field.verbose_name  # type: ignore[attributeAccessIssue]
        link.admin_order_field = field_name  # type: ignore[functionMemberAccess]

        return link


class ModelAdminSearchableForeignKeySelectMixin:
    """Render plain foreign key dropdowns as searchable select2 widgets.

    By default Unfold renders foreign keys as a plain, non-searchable `<select>`.
    Make them searchable using the Select2 widget.
    """

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)  # type: ignore[misc]

        if formfield is not None and type(formfield.widget) is UnfoldAdminSelectWidget:
            widget = UnfoldAdminSelect2Widget()
            widget.choices = formfield.widget.choices
            widget.is_required = formfield.widget.is_required
            formfield.widget = widget

        return formfield


class QFieldCloudModelAdmin(  # type: ignore
    ModelAdminSearchableForeignKeySelectMixin,
    ModelAdminDashboardMixin,
    ModelAdminNoPkOrderChangeListMixin,
    ModelAdminEstimateCountMixin,
    ModelAdminSearchParserMixin,
    ModelAdminListDisplayAutoFkeyFields,
    ModelAdmin,
):
    def has_delete_permission(self, request, obj=None):
        """Reimplementing this Django Admin method to allow deleting related objects in django admin from another ModelAdmin.

        If one tries to delete a Project with already ran Jobs, they cannot, because the Job ModelAdmin has  def has_delete_permission: return True .
        """
        if hasattr(self, "has_direct_delete_permission"):
            perm = f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}"

            if request.resolver_match.view_name.startswith(perm):
                if callable(self.has_direct_delete_permission):
                    return self.has_direct_delete_permission(request, obj)
                else:
                    return self.has_direct_delete_permission

        return super().has_delete_permission(request, obj)


class QfcInlineMixin(ModelAdminSearchableForeignKeySelectMixin):
    """Shared settings of `QfcTabularInline` and `QfcStackedInline`."""

    # NOTE: A custom `formset` must subclass Unfold's `PaginationFormSetMixin`, a plain formset will fail.
    per_page = settings.QFIELDCLOUD_ADMIN_INLINE_PER_PAGE


class QfcTabularInline(QfcInlineMixin, TabularInline):
    """Base for all tabular inlines."""


class QfcStackedInline(QfcInlineMixin, StackedInline):
    """Base for all stacked inlines."""


def admin_urlname_by_obj(value, arg):
    if isinstance(value, User):
        if value.is_person:
            return "admin:core_person_{}".format(arg)
        elif value.is_organization:
            return "admin:core_organization_{}".format(arg)
        elif value.is_team:
            return "admin:core_team_{}".format(arg)
        else:
            raise NotImplementedError("Unknown user type!")
    elif isinstance(value, Job):
        return "admin:core_job_{}".format(arg)
    else:
        return admin_urlname(value._meta, arg)


UserEmailDetails = namedtuple(
    "UserEmailDetails",
    [
        "id",
        "username",
        "first_name",
        "last_name",
        "type",
        "email",
        "date_joined",
        "last_login",
        "has_newsletter_subscription",
        "has_accepted_tos",
        "verified",
        "owner_id",
        "owner_username",
        "owner_email",
        "owner_first_name",
        "owner_last_name",
        "owner_date_joined",
        "owner_last_login",
        "owner_has_newsletter_subscription",
        "owner_has_accepted_tos",
    ],
)


class EmailAddressAdmin(EmailAddressAdminBase, QFieldCloudModelAdmin):
    actions_list = ("export_emails_to_csv",)

    def gen_users_email_addresses(self) -> Generator[UserEmailDetails, None, None]:
        raw_queryset = User.objects.raw(
            """
            WITH u AS (
                SELECT
                    DISTINCT ON (COALESCE(ae.email, u.email)) COALESCE(ae.email, u.email) AS "email",
                    u.id,
                    u.username,
                    u.first_name,
                    u.last_name,
                    u.type,
                    u.last_login,
                    u.date_joined
                FROM
                    core_user u
                    LEFT JOIN account_emailaddress ae ON ae.user_id = u.id AND ae.primary
                WHERE
                    COALESCE(ae.email, u.email) IS NOT NULL
                    AND COALESCE(ae.email, u.email) != ''
                ORDER BY
                    COALESCE(ae.email, u.email),
                    u.type
            )
            SELECT
                u.id,
                u.username,
                u.email,
                u.first_name,
                u.last_name,
                u.date_joined,
                u.last_login,
                u.type,
                p.has_newsletter_subscription,
                p.has_accepted_tos,
                ae.verified,
                oo.id AS "owner_id",
                oo.username AS "owner_username",
                oo.email AS "owner_email",
                oo.first_name AS "owner_first_name",
                oo.last_name AS "owner_last_name",
                oo.date_joined AS "owner_date_joined",
                oo.last_login AS "owner_last_login",
                p.has_newsletter_subscription AS "owner_has_newsletter_subscription",
                p.has_accepted_tos AS "owner_has_accepted_tos"
            FROM
                u
                LEFT JOIN account_emailaddress ae ON ae.user_id = u.id
                LEFT JOIN core_person p ON p.user_ptr_id = u.id
                LEFT JOIN core_organization o ON o.user_ptr_id = u.id
                LEFT JOIN u oo ON oo.id = o.organization_owner_id
                LEFT JOIN core_person oop ON oop.user_ptr_id = oo.id
            ORDER BY u.id
            """
        )

        return (
            UserEmailDetails(
                row.id,
                row.username,
                row.first_name,
                row.last_name,
                row.type,
                row.email,
                row.date_joined,
                row.last_login,
                row.has_newsletter_subscription,
                row.has_accepted_tos,
                row.verified,
                row.owner_id,
                row.owner_username,
                row.owner_email,
                row.owner_first_name,
                row.owner_last_name,
                row.owner_date_joined,
                row.owner_last_login,
                row.owner_has_newsletter_subscription,
                row.owner_has_accepted_tos,
            )
            for row in raw_queryset
        )

    @action(
        description=_("CSV export"),
        url_path="export-emails-to-csv",
        icon="download",
    )
    def export_emails_to_csv(self, request: HttpRequest) -> StreamingHttpResponse:
        """Export all users' email contact details to .csv."""

        class PseudoBuffer:
            # Good idea from https://docs.djangoproject.com/en/4.1/howto/outputting-csv/
            def write(self, value):
                return value

        def human_readable_timestamp() -> str:
            d, h = str(datetime.now(timezone.utc)).split(" ")
            d = d.replace("-", "")
            h = h[:-7].replace(":", "")
            return "_".join([d, h])

        email_rows = self.gen_users_email_addresses()
        pseudo_buffer = PseudoBuffer()
        writer = csv.DictWriter(pseudo_buffer, fieldnames=UserEmailDetails._fields)
        header = {k: k for k in UserEmailDetails._fields}
        write_with_header = chain(
            [writer.writerow(header)],
            (writer.writerow(row._asdict()) for row in email_rows),
        )
        filename = f"qfc_user_email_{human_readable_timestamp()}"

        return StreamingHttpResponse(
            write_with_header,
            content_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}.csv"},
        )


class PrettyJSONWidget(widgets.Textarea):
    def format_value(self, value):
        text_value = json.dumps(json.loads(value), indent=2, sort_keys=True)

        row_lengths = [len(r) for r in text_value.split("\n")]

        self.attrs["rows"] = min(max(len(row_lengths) + 2, 10), 30)
        self.attrs["cols"] = min(max(max(row_lengths) + 2, 40), 120)
        return SafeText(text_value)


def search_parser(
    _request, _queryset, search_term: str, filter_config: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    custom_filter = {}
    CUSTOM_SEARCH_DIVIDER = ":"  # noqa: N806
    if CUSTOM_SEARCH_DIVIDER in search_term:
        prefix, search = search_term.split(CUSTOM_SEARCH_DIVIDER, 1)
        prefix_config = filter_config.get(prefix)
        if prefix_config:
            extra_filters: dict[str, Any] = prefix_config.get("extra_filters") or {}
            filter_keyword = prefix_config["filter"]

            custom_filter = {**custom_filter, **extra_filters}
            custom_filter[filter_keyword] = search

    return custom_filter


def model_admin_url(obj, name: str | None = None) -> SafeText:
    url = resolve_url(admin_urlname_by_obj(obj, SafeText("change")), obj.pk)
    return format_html('<a href="{}" class="text-link">{}</a>', url, name or str(obj))


def format_text(value, syntax: Literal["text", "json"]) -> SafeText:
    if syntax == "json":
        text_value = json.dumps(value, indent=2, sort_keys=True)
    else:
        text_value = str(value)

    if value is None:
        text_value = "<none>"

    return format_html(
        """
        <div
            class="qfc-pretty-field"
            data-type="{}"
        >{}</div>
        """,
        syntax,
        escape(text_value),
    )


class MemberOrganizationInline(QfcTabularInline):
    model = OrganizationMember
    tab = True
    extra = 0

    def has_add_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)

    def has_direct_delete_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)

    def has_change_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)


class MemberTeamInline(QfcTabularInline):
    model = TeamMember
    tab = True
    extra = 0

    def has_add_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)

    def has_direct_delete_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)

    def has_change_permission(self, request, obj):
        if obj is None:
            return True

        return obj.type in (User.Type.PERSON, User.Type.ORGANIZATION)


class UserAccountInline(QfcStackedInline):
    model = UserAccount
    tab = True
    extra = 1
    has_direct_delete_permission = False

    def has_add_permission(self, request, obj):
        return obj is None


class ProjectInline(QfcTabularInline):
    model = Project
    tab = True
    fk_name = "owner"
    extra = 0

    fields = ("owned_project", "created_by", "is_public", "overwrite_conflicts")
    readonly_fields = ("owned_project", "created_by")
    has_direct_delete_permission = False

    def owned_project(self, obj):
        return model_admin_url(obj, obj.name)

    def has_add_permission(self, request, obj):
        return False

    def has_change_permission(self, request, obj):
        return False


class SetRemainingInvitationsForm(BaseDialogForm):
    remaining_invitations = fields.IntegerField(
        label=_("Remaining invitations"),
        initial=get_default_remaining_invitations,
        min_value=0,
        max_value=10000,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text=_("0 disables invitations. N allows N invitations"),
    )


class PersonAdmin(QFieldCloudModelAdmin):
    list_display = (
        "username",
        "first_name",
        "last_name",
        "email",
        "is_superuser",
        "is_staff",
        "is_active",
        "date_joined",
        "last_login",
        # "storage_usage__field",
    )
    list_filter = (
        "date_joined",
        "is_active",
        "is_staff",
    )

    search_fields = ("username__icontains", "email__iexact")

    fields = (
        "storage_usage__field",
        "username",
        "password",
        "email",
        "first_name",
        "last_name",
        "date_joined",
        "last_login",
        "is_superuser",
        "is_staff",
        "is_active",
        "groups",
        "remaining_invitations",
        "remaining_trial_organizations",
        "has_newsletter_subscription",
        "has_accepted_tos",
    )

    readonly_fields = (
        "date_joined",
        "last_login",
        "storage_usage__field",
    )

    inlines = (UserAccountInline,)

    actions_list = (
        {
            "title": _("Actions"),
            "icon": "bolt",
            "items": [
                "set_remaining_invitations",
            ],
        },
    )

    actions_detail = (
        "password_reset_url",
        {
            "title": _("Related"),
            "icon": "link",
            "items": [
                "related_owned_projects",
                "related_project_collaborations",
                "related_owned_organizations",
                "related_subscriptions",
                "related_organization_memberships",
                "related_jobs",
                "related_deltas",
                "related_faulty_deltas",
                "related_audit_logs",
            ],
        },
    )

    @admin.display(description=_("Storage"))
    def storage_usage__field(self, instance) -> str:
        return format_storage_usage(instance.useraccount)

    def save_model(self, request, obj, form, change):
        # Set the password to the value in the field if it's changed.
        if obj.pk:
            if "password" in form.changed_data:
                obj.set_password(obj.password)
        else:
            obj.set_password(obj.password)

        obj.clean()
        obj.save()

    @action(
        description=_("Set remaining invitations"),
        url_path="set-remaining-invitations",
        icon="mail",
        permissions=["change"],
        dialog={
            "title": _("Set remaining invitations"),
            "description": _("Set the number of remaining invitations for all users."),
            "form_class": SetRemainingInvitationsForm,
            "form_submit_text": _("Apply"),
        },
    )
    def set_remaining_invitations(
        self, request: HttpRequest, form: SetRemainingInvitationsForm
    ) -> HttpResponse:
        remaining_invitations = form.cleaned_data["remaining_invitations"]
        updated_count = Person.objects.update(
            remaining_invitations=remaining_invitations
        )

        self.message_user(
            request,
            _("Remaining invitations set to {} for {} user(s).").format(
                remaining_invitations, updated_count
            ),
            messages.SUCCESS,
        )

        # the dialog form is submitted via htmx, so ask htmx to reload the whole page
        return HttpResponse(
            headers={"HX-Redirect": reverse("admin:core_person_changelist")}
        )

    def _get_username(self, request: HttpRequest, object_id: str) -> str:
        return get_object_or_404(self.get_queryset(request), pk=object_id).username

    @action(
        description=_("Owned projects"),
        url_path="related-owned-projects",
        icon="folder",
    )
    def related_owned_projects(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:project_project_changelist", f"owner:{username}"
        )

    @action(
        description=_("Projects collaborations"),
        url_path="related-project-collaborations",
        icon="group_work",
    )
    def related_project_collaborations(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:project_project_changelist", f"collaborator:{username}"
        )

    @action(
        description=_("Owned organizations"),
        url_path="related-owned-organizations",
        icon="corporate_fare",
    )
    def related_owned_organizations(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:core_organization_changelist", f"owner:{username}"
        )

    @action(
        description=_("Subscriptions"),
        url_path="related-subscriptions",
        icon="credit_card",
    )
    def related_subscriptions(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        # the subscription model differs between deployments, so its changelist URL is resolved here
        subscription_meta = get_subscription_model()._meta
        return redirect_to_changelist(
            f"admin:{subscription_meta.app_label}_{subscription_meta.model_name}_changelist",
            username,
        )

    @action(
        description=_("Organization memberships"),
        url_path="related-organization-memberships",
        icon="groups",
    )
    def related_organization_memberships(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:core_organization_changelist", f"member:{username}"
        )

    @action(
        description=_("Jobs"),
        url_path="related-jobs",
        icon="work_history",
    )
    def related_jobs(self, request: HttpRequest, object_id: str) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:core_job_changelist", f"created_by:{username}"
        )

    @action(
        description=_("Deltas"),
        url_path="related-deltas",
        icon="difference",
    )
    def related_deltas(self, request: HttpRequest, object_id: str) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:core_delta_changelist", f"created_by:{username}"
        )

    @action(
        description=_("Faulty deltas"),
        url_path="related-faulty-deltas",
        icon="report",
    )
    def related_faulty_deltas(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:core_faultydeltafile_changelist", f"owner:{username}"
        )

    @action(
        description=_("Audit logs"),
        url_path="related-audit-logs",
        icon="history",
    )
    def related_audit_logs(self, request: HttpRequest, object_id: str) -> HttpResponse:
        username = self._get_username(request, object_id)
        return redirect_to_changelist(
            "admin:auditlog_logentry_changelist", f"user:{username}"
        )

    @action(
        description=_("Generate reset password URL"),
        url_path="password-reset-url",
        icon="lock_reset",
        permissions=["change"],
    )
    @method_decorator(never_cache)
    def password_reset_url(self, request: HttpRequest, object_id: str) -> HttpResponse:
        user = self.get_object(request, object_id)
        if user is None:
            raise Http404(
                _("%(name)s object with primary key %(key)r does not exist.")
                % {
                    "name": self.model._meta.verbose_name,
                    "key": escape(object_id),
                }
            )

        token_generator = EmailAwarePasswordResetTokenGenerator()
        url = reverse(
            "account_reset_password_from_key",
            kwargs={
                "uidb36": user_pk_to_url_str(user),
                "key": token_generator.make_token(user),
            },
        )

        return TemplateResponse(
            request,
            "admin/password_reset_url.html",
            context={
                "user": user,
                "url": request.build_absolute_uri(url),
                "title": _("Password reset"),
                "timeout_days": settings.PASSWORD_RESET_TIMEOUT / 3600 / 24,
            },
        )


class ProjectSecretForm(QfcBaseModelForm):
    class Meta:
        model = Secret
        fields = (
            "project",
            "name",
            "type",
            "assigned_to",
            "organization",
            "value",
            "created_by",
        )

    name = fields.CharField(widget=widgets.TextInput)
    value = fields.CharField(widget=widgets.Textarea)

    def get_initial_for_field(self, field, field_name):
        if self.instance.pk and field_name == "value":
            return ""

        return super().get_initial_for_field(field, field_name)

    def clean(self):
        cleaned_data = super().clean()

        if self.instance.pk:
            type = self.instance.type
        else:
            type = cleaned_data.get("type")

        if type == Secret.Type.PGSERVICE:
            # validate the pg_service.conf
            value = cleaned_data.get("value")

            if value:
                try:
                    pg_service_file.validate_pg_service_conf(value)
                except ValidationError as err:
                    raise ValidationError({"value": err.message})

            # ensure name with PGSERVICE_SECRET_NAME_PREFIX
            name = cleaned_data.get("name")
            if name and not name.startswith(
                pg_service_file.PGSERVICE_SECRET_NAME_PREFIX
            ):
                cleaned_data["name"] = (
                    f"{pg_service_file.PGSERVICE_SECRET_NAME_PREFIX}{name}"
                )

        return cleaned_data


class SecretAdmin(QFieldCloudModelAdmin):
    model = Secret
    form = ProjectSecretForm
    fields = (
        "name",
        "type",
        "assigned_to",
        "project",
        "organization",
        "created_by",
        "created_at",
        "value",
    )
    readonly_fields = ("created_by", "created_at")
    list_display = (
        "name",
        "type",
        "assigned_to",
        "project",
        "organization",
        "created_by",
        "created_at",
    )
    autocomplete_fields = ("project",)

    search_fields = (
        "name__icontains",
        "project__name__icontains",
        "assigned_to__username__icontains",
        "organization__username__icontains",
    )

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = super().get_readonly_fields(request, obj)

        if obj:
            return (*readonly_fields, "name", "type", "project")

        return readonly_fields

    def save_model(self, request, obj, form, change):
        # only set created_by during the first save
        if not change:
            obj.created_by = request.user

        super().save_model(request, obj, form, change)

    def get_changeform_initial_data(self, request):
        project_id = request.GET.get("project_id")
        organization_id = request.GET.get("organization_id")

        try:
            project = Project.objects.get(id=project_id)
        except Project.DoesNotExist:
            project = None

        try:
            organization = Organization.objects.get(id=organization_id)
        except Organization.DoesNotExist:
            organization = None

        return {
            "project": project,
            "organization": organization,
        }


def get_secret_add_url(parent_field: str, object_id: str) -> str:
    """Returns the secret add view URL, prefilled with the parent organization or project, see `SecretAdmin.get_changeform_initial_data`."""
    return f"{reverse('admin:core_secret_add')}?{urlencode({f'{parent_field}_id': object_id})}"


class SecretInlineBase(QfcTabularInline):
    model = Secret
    tab = True
    fields = ("link_to_secret", "type", "assigned_to", "created_by")
    readonly_fields = ("link_to_secret",)
    max_num = 0
    extra = 0
    # the "Add secret" button below the inline table
    template_after = "admin/inline_add_secret.html"
    # the organization or project being edited, set in `get_formset`
    parent_obj: Any = None

    def get_formset(self, request, obj=None, **kwargs):
        # Django creates the inline instances per request, so keeping the parent here is safe
        self.parent_obj = obj
        return super().get_formset(request, obj, **kwargs)

    @property
    def add_secret_url(self) -> str:
        """The URL of the "Add secret" button below the inline table."""
        return get_secret_add_url(self.parent_obj._meta.model_name, self.parent_obj.pk)

    @admin.display(description=_("Name"))
    def link_to_secret(self, obj):
        url = reverse("admin:core_secret_change", args=[obj.pk])
        return format_html('<a href="{}" class="text-link">{}</a>', url, obj.name)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def redirect_to_add_secret(parent_field: str, object_id: str) -> HttpResponse:
    """Redirects to the secret add view, prefilled with the parent organization or project."""
    return HttpResponseRedirect(get_secret_add_url(parent_field, object_id))


def redirect_to_changelist(url_name: str, search: str) -> HttpResponse:
    """Redirects to a changelist filtered by the admin search, used by the "Related" detail actions."""
    return HttpResponseRedirect(f"{reverse(url_name)}?{urlencode({'q': search})}")


class OrganizationSecretInline(SecretInlineBase):
    fk_name = "organization"


class DeltaInline(QfcTabularInline):
    model = ApplyJob.deltas_to_apply.through
    tab = True

    fields = (
        "delta",
        "status",
        # TODO find a way to use dynamic fields
        # "feedback__pre",
    )
    has_direct_delete_permission = False

    def has_add_permission(self, request, obj):
        return False

    # def feedback__pre(self, instance):
    #     return format_text(instance.feedback, "json")


class IsFinalizedJobFilter(admin.SimpleListFilter):
    title = _("finalized job")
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

        if value == "not finalized":
            return queryset.unfinished()
        elif value == "finalized":
            return queryset.finished()
        else:
            raise NotImplementedError(
                f"Unknown filter: {value} (was expecting 'finalized' or 'not finalized')"
            )


class JobAdmin(QFieldCloudModelAdmin):
    list_display = (
        "id",
        "project",
        "type",
        "status",
        "error_type",
        "created_by",
        "created_at",
        "updated_at",
    )
    list_filter = ("type", "status", "updated_at", IsFinalizedJobFilter)
    list_select_related = ("project", "project__owner", "created_by")
    exclude = ("feedback", "output")
    ordering = ("-updated_at",)
    search_fields = (
        "project__name__iexact",
        "project__owner__username__iexact",
        "id",
        "project__id__iexact",
    )
    readonly_fields = (
        "project",
        "status",
        "error_type",
        "type",
        "qgis_version",
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
        "docker_started_at",
        "docker_finished_at",
        "output__pre",
        "feedback__pre",
    )
    has_direct_delete_permission = False

    actions_detail = (
        "rerun_job",
        "export_applyjob_deltafile",
    )

    search_parser_config = {
        "created_by": {
            "filter": "created_by__username__iexact",
        },
    }

    def get_queryset(self, request):
        return super().get_queryset(request).defer("output", "feedback")

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)

        if obj and obj.type == Job.Type.DELTA_APPLY:
            obj = ApplyJob.objects.get(pk=obj.pk)

        return obj

    def get_inline_instances(self, request, obj=None):
        inline_instances = super().get_inline_instances(request, obj)

        if isinstance(obj, ApplyJob):
            for inline_instance in inline_instances:
                if inline_instance.parent_model == Job:
                    inline_instance.parent_model = ApplyJob

        return inline_instances

    def get_inlines(self, request, obj=None):
        inlines = [*super().get_inlines(request, obj)]

        if obj and obj.type == Job.Type.DELTA_APPLY:
            inlines.append(DeltaInline)

        return inlines

    def error_type(self, instance):
        if instance.feedback and "error_type" in instance.feedback:
            return f"{instance.feedback['error_type']}".strip()

        return None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def output__pre(self, instance):
        return format_text(instance.output, "text")

    def feedback__pre(self, instance):
        return format_text(instance.feedback, "json")

    def has_export_applyjob_deltafile_permission(
        self, request: HttpRequest, object_id: str | None = None
    ) -> bool:
        """Only apply jobs have deltas to export."""
        return Job.objects.filter(pk=object_id, type=Job.Type.DELTA_APPLY).exists()

    @action(
        description=_("Download deltafile"),
        url_path="export-deltafile",
        icon="download",
        permissions=["export_applyjob_deltafile"],
    )
    def export_applyjob_deltafile(
        self, request: HttpRequest, object_id: str
    ) -> HttpResponse:
        apply_job = ApplyJob.objects.get(id=object_id)
        deltas_qs = apply_job.deltas_to_apply.order_by("created_at").values_list(
            "content", flat=True
        )
        project_id = apply_job.project_id
        deltafile = delta_utils.generate_deltafile(deltas_qs, project_id)

        return JsonResponse(
            deltafile,
            content_type="application/json",
            headers={
                "Content-Disposition": f"attachment; filename=applyjob_deltas_{project_id}.json"
            },
            json_dumps_params={
                "indent": 2,
                "sort_keys": True,
            },
        )

    @action(description=_("Re-run job"), url_path="rerun", icon="replay")
    def rerun_job(self, request: HttpRequest, object_id: str) -> HttpResponse:
        Job.objects.filter(pk=object_id).update(status=Job.Status.PENDING)
        return HttpResponseRedirect(reverse("admin:core_job_change", args=[object_id]))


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
        redirect_url = reverse("admin:core_delta_change", args=[object_id])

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
        deltafile = delta_utils.generate_deltafile(deltas_qs, project_id)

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


class OrganizationMemberInline(QfcTabularInline):
    model = OrganizationMember
    tab = True
    fk_name = "organization"
    extra = 0

    # These fields must be autocomplete due to performance issue in the default Django admin theme, as the foreign key dropdown renders all the options.
    autocomplete_fields = (
        "member",
        "created_by",
        "updated_by",
    )
    readonly_fields = (
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
    )


class TeamInline(QfcTabularInline):
    model = Team
    tab = True
    fk_name = "team_organization"
    extra = 0

    fields = ("username",)
    has_direct_delete_permission = False

    def has_add_permission(self, request, obj):
        return False

    def has_change_permission(self, request, obj):
        return False


class OrganizationAdmin(QFieldCloudModelAdmin):
    inlines = (
        UserAccountInline,
        ProjectInline,
        OrganizationMemberInline,
        TeamInline,
        OrganizationSecretInline,
    )

    fields = (
        "storage_usage__field",
        "username",
        "email",
        "organization_owner",
        "default_project_role_for_members",
        "date_joined",
        "active_users_links",
    )
    list_display = (
        "username",
        "email",
        "organization_owner",
        "date_joined",
    )

    search_fields = (
        "username__icontains",
        "organization_owner__username__icontains",
        "email__iexact",
        "organization_owner__email__iexact",
    )

    readonly_fields = (
        "date_joined",
        "storage_usage__field",
        "active_users_links",
    )

    list_select_related = ("organization_owner", "useraccount")

    list_filter = ("date_joined",)

    autocomplete_fields = ("organization_owner",)

    search_parser_config = {
        "owner": {
            "filter": "organization_owner__username__iexact",
        },
        "member": {
            "filter": "membership_roles__user__username__iexact",
        },
    }

    @admin.display(description=_("Active members"))
    def active_users_links(self, instance) -> str:
        persons = instance.useraccount.current_subscription.active_users
        userlinks = "<p> - </p>"

        if persons:
            userlinks = "<br>".join(model_admin_url(p, p.username) for p in persons)

        help_text = """
        <p style="font-size: 11px; color: var(--body-quiet-color)">
            Active members have triggererd at least one job or uploaded at least one delta in the current billing period.
            These are all the users who will be billed -- plan included or additional.
        </p>
        """
        return format_html(f"{userlinks} {help_text}")

    @admin.display(description=_("Storage"))
    def storage_usage__field(self, instance) -> str:
        return format_storage_usage(instance.useraccount)

    def save_formset(self, request, form, formset, change):
        for form_obj in formset:
            if isinstance(form_obj.instance, OrganizationMember):
                # add created_by only if it's a newly created OrganizationMember
                if form_obj.instance.id is None:
                    form_obj.instance.created_by = request.user

                form_obj.instance.updated_by = request.user

        super().save_formset(request, form, formset, change)


class TeamMemberInline(QfcTabularInline):
    model = TeamMember
    tab = True
    fk_name = "team"
    extra = 0

    autocomplete_fields = ("member",)


class TeamAdmin(QFieldCloudModelAdmin):
    inlines = (TeamMemberInline,)

    list_display = (
        "username",
        "date_joined",
    )

    fields = (
        "username",
        "team_organization",
    )

    search_fields = ("username__icontains", "team_organization__username__iexact")

    list_filter = ("date_joined",)

    autocomplete_fields = ("team_organization",)

    def save_model(self, request, obj, form, change):
        if not obj.username.startswith("@"):
            obj.username = f"@{obj.team_organization.username}/{obj.username}"

        obj.save()

    def get_form(
        self,
        request: Any,
        obj: Any | None = None,
        change: bool | None = None,
        **kwargs: Any,
    ) -> Any:
        if obj:
            # hide the organization prefix of the team, so the Team admin can be saved without
            # the need to manually edit the username
            obj.username = obj.username.replace(
                f"@{obj.team_organization.username}/", ""
            )

        return super().get_form(request, obj, bool(change), **kwargs)


class InvitationAdmin(InvitationAdminBase, QFieldCloudModelAdmin):
    list_display = ("email", "inviter", "created", "sent", "accepted")
    list_select_related = ("inviter",)
    list_filter = (
        "accepted",
        "created",
        "sent",
    )
    search_fields = ("email__icontains", "inviter__username__iexact")


class UserAccountAdmin(QFieldCloudModelAdmin):
    """The sole purpose of this admin module is only to support autocomplete fields in Django admin."""

    ordering = (Lower("user__username"),)  # type: ignore
    search_fields = ("user__username__icontains",)
    list_select_related = ("user",)

    def get_search_results(
        self, request: HttpRequest, queryset: QuerySet, search_term: str
    ) -> tuple[QuerySet, bool]:
        queryset, may_have_duplicates = super().get_search_results(
            request, queryset, search_term
        )

        # Exclude teams from the autocomplete results
        return queryset.exclude(user__type=User.Type.TEAM), may_have_duplicates

    def has_module_permission(self, request: HttpRequest) -> bool:
        # hide this module from Django admin, it is accessible via "Person" and "Organization" as inline edit
        return False


class UserAdmin(QFieldCloudModelAdmin):
    """The sole purpose of this admin module is only to support autocomplete fields in Django admin."""

    ordering = (Lower("username"),)  # type: ignore
    search_fields = ("username__icontains",)

    def has_module_permission(self, request: HttpRequest) -> bool:
        # hide this module from Django admin, it is accessible via "Person" and "Organization" as inline edit
        return False


class ContentTypeFilter(MultipleDropdownFilter):
    title = "Content Types"
    parameter_name = "content_types"

    def lookups(self, request: HttpRequest, model_admin) -> list[tuple[int, str]]:
        qs = (
            ContentType.objects.annotate(
                label=Concat("app_label", models.Value("."), "model")
            )
            .order_by("model", "app_label")
            .values_list("id", "label")
        )
        return list(qs)

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[LogEntry]
    ) -> QuerySet[LogEntry]:
        values = self.value()

        if values:
            return queryset.filter(content_type_id__in=values)

        return queryset


class TzAwareRangeDateTimeFilter(RangeDateTimeFilter):
    """Range filter that reads the entered datetimes in the user's timezone."""

    def queryset(self, request: HttpRequest, queryset: QuerySet) -> QuerySet:
        form = self.form_class(name=self.parameter_name, data=self.used_parameters)
        form.is_valid()

        value_from = form.cleaned_data.get(f"{self.parameter_name}_from")
        value_to = form.cleaned_data.get(f"{self.parameter_name}_to")

        if value_from:
            queryset = queryset.filter(**{f"{self.parameter_name}__gte": value_from})

        if value_to:
            queryset = queryset.filter(**{f"{self.parameter_name}__lte": value_to})

        return queryset


class LogEntryAdmin(
    ModelAdminNoPkOrderChangeListMixin,
    ModelAdminEstimateCountMixin,
    ModelAdminSearchParserMixin,
    BaseLogEntryAdmin,
    ModelAdmin,
):
    date_hierarchy = None

    list_filter = (
        ("timestamp", TzAwareRangeDateTimeFilter),
        "action",
        ContentTypeFilter,
    )
    list_filter_submit = True

    search_parser_config = {
        "user": {
            "filter": "actor__username__iexact",
        },
    }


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


class GroupAdmin(QFieldCloudModelAdmin):
    pass


class SiteAdmin(SiteAdminBase, QFieldCloudModelAdmin):  # type: ignore[misc]
    pass


class SocialAppAdmin(SocialAppAdminBase, QFieldCloudModelAdmin):
    pass


class SocialAccountAdmin(SocialAccountAdminBase, QFieldCloudModelAdmin):
    pass


class SocialTokenAdmin(SocialTokenAdminBase, QFieldCloudModelAdmin):
    pass


class CronJobLogAdmin(CronJobLogAdminBase, QFieldCloudModelAdmin):
    pass


class CronJobLockAdmin(QFieldCloudModelAdmin):
    pass


class AccessAttemptAdmin(AccessAttemptAdminBase, QFieldCloudModelAdmin):
    pass


class AccessFailureLogAdmin(AccessFailureLogAdminBase, QFieldCloudModelAdmin):
    pass


class AccessLogAdmin(AccessLogAdminBase, QFieldCloudModelAdmin):
    pass


Invitation = get_invitation_model()

# Unregister admins from other Django apps
qfc_admin_site.unregister(Invitation)
qfc_admin_site.unregister(TokenProxy)
qfc_admin_site.unregister(EmailAddress)
qfc_admin_site.unregister(LogEntry)
qfc_admin_site.unregister(AccessAttempt)
qfc_admin_site.unregister(AccessFailureLog)
qfc_admin_site.unregister(AccessLog)
qfc_admin_site.unregister([Config])
qfc_admin_site.unregister(Site)
qfc_admin_site.unregister(SocialApp)
qfc_admin_site.unregister(SocialAccount)
qfc_admin_site.unregister(SocialToken)
qfc_admin_site.unregister(CronJobLog)
qfc_admin_site.unregister(CronJobLock)

qfc_admin_site.register(Invitation, InvitationAdmin)
qfc_admin_site.register(Person, PersonAdmin)
qfc_admin_site.register(Organization, OrganizationAdmin)
qfc_admin_site.register(Team, TeamAdmin)
qfc_admin_site.register(Secret, SecretAdmin)
qfc_admin_site.register(Delta, DeltaAdmin)
qfc_admin_site.register(Job, JobAdmin)
qfc_admin_site.register(LogEntry, LogEntryAdmin)
qfc_admin_site.register(FaultyDeltaFile, FaultyDeltaFilesAdmin)
qfc_admin_site.register(Group, GroupAdmin)
qfc_admin_site.register(Site, SiteAdmin)
qfc_admin_site.register(SocialApp, SocialAppAdmin)
qfc_admin_site.register(SocialAccount, SocialAccountAdmin)
qfc_admin_site.register(SocialToken, SocialTokenAdmin)
qfc_admin_site.register(CronJobLog, CronJobLogAdmin)
qfc_admin_site.register(CronJobLock, CronJobLockAdmin)
qfc_admin_site.register(AccessAttempt, AccessAttemptAdmin)
qfc_admin_site.register(AccessFailureLog, AccessFailureLogAdmin)
qfc_admin_site.register(AccessLog, AccessLogAdmin)

# The sole purpose of the `User` and `UserAccount` admin modules is only to support autocomplete fields in Django admin
qfc_admin_site.register(User, UserAdmin)
qfc_admin_site.register(UserAccount, UserAccountAdmin)
qfc_admin_site.register(EmailAddress, EmailAddressAdmin)
qfc_admin_site.register([Config], ConstanceAdmin)
