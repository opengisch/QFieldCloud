from django import forms
from unfold.widgets import UnfoldAdminSelect2Widget


class TagsWidget(UnfoldAdminSelect2Widget, forms.SelectMultiple):
    """Unfold's `select2` with multi-select support."""

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("attrs", {})

        # Setting `data-tags` HTML attribute instructs `select2` to enable adding names that aren't in the options.
        # See https://select2.org/configuration/data-attributes/#camelcase-options and https://select2.org/tagging/
        kwargs["attrs"].setdefault("data-tags", "true")

        super().__init__(*args, **kwargs)
