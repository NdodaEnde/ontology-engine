"""Read side of the registry: load action_type definitions and resolve roles."""

from dataclasses import dataclass
from typing import Optional

from psycopg.rows import dict_row

from .errors import NotAuthorized, UnknownAction


@dataclass
class ActionType:
    api_name: str
    applies_to_type: Optional[str]
    params_schema: dict
    function_ref: str
    requires_approval: bool
    approver_role: Optional[str]
    proposer_role: Optional[str]
    side_effect: Optional[str]


def load_action_type(conn, api_name: str) -> ActionType:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT api_name, applies_to_type, params_schema, function_ref,
                  requires_approval, approver_role, proposer_role, side_effect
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


def authorize_proposer(cur, at: ActionType, actor: str) -> None:
    """Who may INITIATE an action — propose it, or execute it directly.

    Deliberately distinct from approver_role, which governs who may APPROVE.
    Two separate questions: "may you ask for this?" and "may you sanction it?".
    Collapsing them would mean anyone able to propose a restricted action could
    also be handed approval rights by a single mis-set role.

    Enforced HERE in core, on both initiation paths (propose + direct execute),
    so no caller — API, human, or model — can route around it. A null
    proposer_role means unrestricted, matching approver_role's semantics."""
    if at.proposer_role and not user_has_role(cur, actor, at.proposer_role):
        raise NotAuthorized(
            f"{actor} lacks role {at.proposer_role!r} required to propose {at.api_name}"
        )
