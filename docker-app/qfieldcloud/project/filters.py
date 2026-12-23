from typing import Any

import django_filters
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from qfieldcloud.project.enums import ProjectRoleOrigins
from qfieldcloud.project.models import Project
from qfieldcloud.project.utils.tags_utils import clean_tag_names


class IncludePublicChoices(models.IntegerChoices):
    EXCLUDE = 0, "Exclude"
    INCLUDE = 1, "Include"


class IncludeArchivedChoices(models.IntegerChoices):
    EXCLUDE = 0, "Exclude"
    INCLUDE = 1, "Include"


class TagsMatchChoices(models.TextChoices):
    ALL = "all", "All of the tags"
    ANY = "any", "Any of the tags"


class MultipleCharField(forms.Field):
    """A form field taking every value of a repeated query parameter, e.g. `?tags=a&tags=b`.

    Args:
        max_values: the most values accepted, more are rejected as invalid.
    """

    widget = forms.MultipleHiddenInput

    def __init__(self, *, max_values: int, **kwargs: Any) -> None:
        self.max_values = max_values

        super().__init__(**kwargs)

    def to_python(self, value: Any) -> list[str]:
        if not value:
            return []

        return list(value)

    def validate(self, value: list[str]) -> None:
        super().validate(value)

        if len(value) > self.max_values:
            raise ValidationError(
                "At most %(max_values)d values are allowed.",
                code="too_many_values",
                params={"max_values": self.max_values},
            )


class MultipleCharFilter(django_filters.Filter):
    field_class = MultipleCharField


class ProjectFilterSet(django_filters.FilterSet):
    name = django_filters.CharFilter(
        field_name="name", label="Project name", lookup_expr="iexact"
    )
    owner = django_filters.CharFilter(
        field_name="owner__username",
        label="Project owner username",
        lookup_expr="iexact",
    )
    include_public = django_filters.ChoiceFilter(
        label="Include public projects (can be provided with it's deprecated name `include-public`)",
        choices=IncludePublicChoices.choices,
        method="filter_include_public",
    )
    exclude_project_type = django_filters.ChoiceFilter(
        label="Exclude projects of this type",
        choices=Project.ProjectType.choices,
        method="filter_exclude_project_type",
    )
    tags = MultipleCharFilter(
        label="Only the projects with these tags, ignoring case. Repeat the parameter for several tags.",
        method="filter_tags",
        max_values=settings.FILTER_TAGS_LIMIT,
    )
    tags_match = django_filters.ChoiceFilter(
        label="Whether the projects need all (default) or any of the `tags`",
        choices=TagsMatchChoices.choices,
        # `tags_match` is declared here so only `all` or `any` are accepted.
        # The real filtering happens in `filter_tags()`, and nothing happens here.
        method="filter_noop",
    )
    include_archived = django_filters.ChoiceFilter(
        label="Include archived projects. Without it, they are included; send 0 to hide them.",
        choices=IncludeArchivedChoices.choices,
        method="filter_include_archived",
    )

    def filter_include_public(
        self, queryset: models.QuerySet[Project], name: str, value: str
    ) -> models.QuerySet[Project]:
        if value != "1":
            queryset = queryset.exclude(user_role_origin=ProjectRoleOrigins.PUBLIC)

        return queryset

    def filter_include_archived(
        self, queryset: models.QuerySet[Project], name: str, value: str
    ) -> models.QuerySet[Project]:
        """Hide the archived projects only when the client sends `include_archived=0`.

        Without the parameter every project is returned, so clients that don't know
        about archiving still get all their projects.
        """
        if value == str(IncludeArchivedChoices.EXCLUDE):
            return queryset.archived(is_archived=False)  # type: ignore[attr-defined]

        return queryset

    def filter_exclude_project_type(
        self, queryset: models.QuerySet[Project], name: str, value: str
    ) -> models.QuerySet[Project]:
        return queryset.exclude(project_type=value)

    def filter_tags(
        self, queryset: models.QuerySet[Project], name: str, value: list[str]
    ) -> models.QuerySet[Project]:
        """Return only the projects that have the given tags.

        By default a project needs every one of the tags. With `tags_match=any` it
        needs just one of them.
        """
        tag_names = clean_tag_names(value)
        match_all = self.form.cleaned_data.get("tags_match") != TagsMatchChoices.ANY

        return queryset.filter_by_tags(tag_names, match_all=match_all)  # type: ignore[attr-defined]

    def filter_noop(
        self, queryset: models.QuerySet[Project], name: str, value: str
    ) -> models.QuerySet[Project]:
        """Do nothing and return the projects as they are.

        Used by `tags_match`, which only checks its value. `filter_tags()` reads it.
        """
        return queryset

    def filter_queryset(
        self, queryset: models.QuerySet[Project]
    ) -> models.QuerySet[Project]:
        if self.form.cleaned_data.get("include_public") != "":
            return super().filter_queryset(queryset)

        # This is a workaround to make the filter work with the `include-public` parameter,
        # since Django does not have a good support for hyphens in field names and it was previously used in the API.
        if "include-public" in self.form.data:
            self.form.cleaned_data["include_public"] = self.form.data["include-public"]

        return super().filter_queryset(queryset)

    class Meta:
        model = Project
        fields = [
            "name",
            "owner",
            "include_public",
            "exclude_project_type",
            "tags",
            "tags_match",
            "include_archived",
        ]
