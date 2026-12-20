from typing import Any

from django.db import models


class TagField(models.ManyToManyField):
    """Many-to-many relation to `project.Tag` with the tag defaults in one place.

    Usage: `tags = TagField(related_name="projects")`.
    """

    def __init__(self, **kwargs: Any) -> None:
        kwargs["to"] = "project.Tag"
        kwargs.setdefault("blank", True)

        super().__init__(**kwargs)

    def deconstruct(self) -> Any:
        name, path, args, kwargs = super().deconstruct()

        del kwargs["to"]

        if self.blank:
            kwargs.pop("blank", None)
        else:
            kwargs["blank"] = False

        return name, path, args, kwargs

    def formfield(self, **kwargs):
        from qfieldcloud.project.widgets import TagsWidget

        kwargs.setdefault("widget", TagsWidget)

        return super().formfield(**kwargs)
