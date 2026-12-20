from collections.abc import Iterable

from constance import config
from django.core.exceptions import ValidationError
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

        if not name:
            continue

        if len(name) > TAG_NAME_MAX_LENGTH:
            raise TagNameTooLongError(
                f"Tag names can have at most {TAG_NAME_MAX_LENGTH} characters."
            )

        key = name.upper()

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
    is resolved to either a public tag or the project owner's tag, if missing
    it is created. Tags removed from the project are deleted unless another
    project still uses them. Public tags are never deleted.

    Raises:
        TagNameTooLongError: a name is too long, see `clean_tag_names()`.
        TagLimitExceededError: the project would end up with more tags than
            `MAX_TAGS_PER_PROJECT`.
    """
    names = clean_tag_names(raw_names)

    check_tag_limit(names)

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

    Checking the public tags first stops users from creating a private tag with a
    public tag's name. For example typing `Archived` attaches the `archived` public tag.
    If a public tag with that name doesn't exist, it's attached to the owner's own tag
    with that name or a new one is created if missing.
    """
    public_tag = Tag.objects.public().filter(name__iexact=name).first()

    if public_tag is not None:
        return public_tag

    tag, _created = Tag.objects.get_or_create(
        owner=owner,
        name__iexact=name,
        defaults={"name": name},
    )

    return tag


def check_tag_limit(tags: list[str]) -> None:
    """Raise if `tags` is more than `MAX_TAGS_PER_PROJECT`."""
    limit = config.MAX_TAGS_PER_PROJECT

    if limit == -1:
        return

    if len(tags) > limit:
        raise TagLimitExceededError(f"A project can have at most {limit} tags.")


def validate_and_clean_tag_names(raw_names: Iterable[str]) -> list[str]:
    """Return the cleaned tag names for a form, see `clean_tag_names()`.

    Raises:
        ValidationError: `TagNameTooLongError` or `TagLimitExceededError`.
    """
    try:
        tag_names = clean_tag_names(raw_names)
        check_tag_limit(tag_names)
    except (TagNameTooLongError, TagLimitExceededError) as err:
        raise ValidationError(err.detail, code=err.code)

    return tag_names
