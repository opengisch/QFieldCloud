import io
import logging
from datetime import datetime
from typing import IO, NamedTuple

import mypy_boto3_s3
from django.conf import settings

logger = logging.getLogger(__name__)


class S3ObjectVersion:
    """A QFC wrapper around a raw `S3ObjectVersion` from `boto3`.

    Todo:
        * Delete with QF-4963 Drop support for legacy storage
    """

    def __init__(
        self, name: str, data: mypy_boto3_s3.service_resource.ObjectVersion
    ) -> None:
        self.name = name
        self._data = data

    @property
    def id(self) -> str:
        """Returns the version id."""
        # NOTE id and version_id are the same thing
        return self._data.id

    @property
    def key(self) -> str:
        return self._data.key

    @property
    def last_modified(self) -> datetime:
        return self._data.last_modified

    @property
    def size(self) -> int:
        return self._data.size

    @property
    def e_tag(self) -> str:
        return self._data.e_tag

    @property
    def md5sum(self) -> str:
        return self._data.e_tag.replace('"', "")

    @property
    def is_latest(self) -> bool:
        return self._data.is_latest

    @property
    def display(self) -> str:
        return self.last_modified.strftime("v%Y%m%d%H%M%S")


class S3ObjectWithVersions(NamedTuple):
    """A QFC wrapper around a raw `S3Object` from `boto3`.

    Todo:
        * Delete with QF-4963 Drop support for legacy storage
    """

    latest: S3ObjectVersion
    versions: list[S3ObjectVersion]

    @property
    def total_size(self) -> int:
        """Total size of all versions."""
        # latest is also in versions
        return sum(v.size for v in self.versions if v.size is not None)


def strip_json_null_bytes(file: IO) -> IO:
    """Return JSON string stream without NULL chars."""
    result = io.BytesIO()
    result.write(file.read().decode().replace(r"\u0000", "").encode())
    file.seek(0)
    result.seek(0)

    return result


def get_file_storage_choices() -> list[tuple[str, str]]:
    """Returns configured storages keys. Can be used e.g. for ModelForm's field choices."""
    storages = list(settings.STORAGES.keys())[:-1]
    return [(storage, storage) for storage in storages]
