"""Static parameter validation against an action_type's params_schema (JSON Schema)."""

import jsonschema

from .errors import ValidationError


def validate_params(params: dict, schema: dict) -> None:
    try:
        jsonschema.validate(instance=params, schema=schema)
    except jsonschema.ValidationError as e:
        raise ValidationError(e.message) from e
