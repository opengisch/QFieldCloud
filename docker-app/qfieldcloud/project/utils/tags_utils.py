from collections.abc import Iterable

from constance import config
from django.db import transaction
from qfieldcloud.core.exceptions import TagLimitExceededError, TagNameTooLongError
from qfieldcloud.core.models import User
from qfieldcloud.project.models import (
    TAG_NAME_MAX_LENGTH,
    Project,
    Tag,
    collapse_whitespace,
)


def clean_tag_names(raw_names: Iterable[str]) -> list[str]:
    """Turn raw tag names into the names to store.

    Collapses the whitespace of each name, drops the empty ones, removes duplicates
    ignoring case and sorts them. The first spelling of a duplicate wins.

    The names are sorted so that concurrent transactions creating the same new tags
    insert them in the same order, and can't deadlock each other.

    Raises:
        TagNameTooLongError: a name is longer than `TAG_NAME_MAX_LENGTH` once its
            whitespace is collapsed.
    """
    # Keyed by the upper-cased name, the same way the unique constraints compare names.
    names_by_key: dict[str, str] = {}

    for raw_name in raw_names:
        name = collapse_whitespace(raw_name)

        # Drop the names that were empty or only whitespace.
        if not name:
            continue

        # Checked after collapsing, so the extra spaces don't count towards the limit.
        if len(name) > TAG_NAME_MAX_LENGTH:
            raise TagNameTooLongError(
                f"Tag names can have at most {TAG_NAME_MAX_LENGTH} characters."
            )

        key = name.upper()

        # Remove duplicates ignoring case. Names differing only in case share a key,
        # so the first one in the input is kept and the later ones are skipped:
        # `["Survey", "SURVEY", "survey"]` becomes `["Survey"]`.
        if key not in names_by_key:
            names_by_key[key] = name

    sorted_names = []

    # Sort ignoring case, so concurrent transactions insert new tags in the same
    # order and can't deadlock each other.
    for key in sorted(names_by_key):
        sorted_names.append(names_by_key[key])

    return sorted_names


def set_project_tags(project: Project, raw_names: Iterable[str]) -> None:
    """Set the project's tags to exactly the given names.

    The tag names are cleaned first, see `clean_tag_names()`. Then each name
    is resolved to either a system tag or the project owner's tag, if missing
    it is created. Tags removed from the project are deleted unless another
    project still uses them. System tags are never deleted.

    Raises:
        TagNameTooLongError: a name is too long, see `clean_tag_names()`.
        TagLimitExceededError: the project would end up with more tags than
            `MAX_TAGS_PER_PROJECT`.
    """
    names = clean_tag_names(raw_names)

    _check_tag_limit(names)

    with transaction.atomic():
        project = (
            Project.objects.select_for_update(of=("self",))
            .select_related("owner")
            .get(pk=project.pk)
        )

        tags = []

        for name in names:
            tags.append(_get_or_create_tag(project.owner, name))

        new_tag_ids = set()

        for tag in tags:
            new_tag_ids.add(tag.pk)

        removed_tag_ids = set()

        for current_tag_id in project.tags.values_list("pk", flat=True):
            if current_tag_id not in new_tag_ids:
                removed_tag_ids.add(current_tag_id)

        project.tags.set(tags)
        Tag.objects.prune_unused(removed_tag_ids)


def _get_or_create_tag(owner: User, name: str) -> Tag:
    """Return the tag to attach for a given tag `name`, ignoring case.

    Checking the system tags first stops users from creating a private tag with a
    system tag's name. For example typing `Archived` attaches the `archived` system tag.
    If a system tag with that name doesn't exist, it's attached to the owner's own tag
    with that name or a new one is created if missing.
    """
    system_tag = Tag.objects.system().filter(name__iexact=name).first()

    if system_tag is not None:
        return system_tag

    tag, _created = Tag.objects.get_or_create(
        owner=owner,
        name__iexact=name,
        defaults={"name": name},
    )

    return tag


def _check_tag_limit(tags: list[str]) -> None:
    """Raise if `tags` is more than `MAX_TAGS_PER_PROJECT`."""
    limit = config.MAX_TAGS_PER_PROJECT

    if limit == -1:
        return

    if len(tags) > limit:
        raise TagLimitExceededError(f"A project can have at most {limit} tags.")
