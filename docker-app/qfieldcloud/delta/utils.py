import json
import os
from collections.abc import Iterable
from typing import Any
from uuid import UUID

import jsonschema


def get_deltafile_schema_validator() -> jsonschema.Draft7Validator:
    """Creates a JSON schema validator to check whether the provided delta file is valid.

    Returns:
        jsonschema.Draft7Validator -- JSON Schema validator
    """
    schema_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "deltafile_01.json"
    )

    with open(schema_file) as f:
        schema_dict = json.load(f)

    jsonschema.Draft7Validator.check_schema(schema_dict)

    return jsonschema.Draft7Validator(schema_dict)


def generate_deltafile(
    deltas: Iterable[dict[str, Any]],
    project_id: UUID,
    id: UUID = UUID("111111111-1111-1111-1111-11111111111"),
) -> dict[str, Any]:
    """Returns a deltafile-structured dictionary with the given deltas.

    The given deltas must be an iterable with at least one element.

    Args:
        deltas: deltas in the deltafile
        project_id: project ID
        id: deltafile UUID
    """
    deltas = list(deltas)
    deltafile = {
        "deltas": deltas,
        "files": [],
        "id": id,
        "project": project_id,
        "version": "1.0",
    }

    return deltafile
