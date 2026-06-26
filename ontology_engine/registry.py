"""Read side of the registry: load action_type definitions and resolve roles."""

from dataclasses import dataclass
from typing import Optional

from psycopg.rows import dict_row

from .errors import UnknownAction


@dataclass
class ActionType:
    api_name: str
    applies_to_type: Optional[str]
    params_schema: dict
    function_ref: str
    requires_approval: bool
    approver_role: Optional[str]
    side_effect: Optional[str]


def load_action_type(conn, api_name: str) -> ActionType:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT api_name, applies_to_type, params_schema, function_ref,
                  requires_approval, approver_role, side_effect
             FROM action_type WHERE api_name = %s""",
        (api_name,),
    )
    row = cur.fetchone()
    if row is None:
        raise UnknownAction(api_name)
    return ActionType(**row)


def user_has_role(cur, username: str, role: str) -> bool:
    cur.execute(
        "SELECT 1 FROM user_role WHERE username = %s AND role = %s",
        (username, role),
    )
    return cur.fetchone() is not None
