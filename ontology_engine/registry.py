"""Read side of the registry: load action_type definitions, resolve roles, and
load the capability declarations the pre-flight profile is derived from."""

from dataclasses import dataclass
from typing import Optional

from psycopg.rows import dict_row

from .capability import AlertClass, Binding, LatencyClass, SourceTier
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


# --- capability declarations -------------------------------------------------
# Kept here rather than in capability.py so that module stays database-free: the
# derivation is pure mechanism and its tests must not need Postgres to run.

def load_alert_classes(conn, workflow: str) -> tuple:
    """What each alert class of a workflow requires, as declared in the registry."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT api_name, requires, requires_any FROM alert_class "
        "WHERE workflow = %s ORDER BY api_name",
        (workflow,),
    )
    return tuple(
        AlertClass(
            name=r["api_name"],
            requires=tuple(r["requires"] or ()),
            requires_any=tuple(tuple(g) for g in (r["requires_any"] or ())),
        )
        for r in cur.fetchall()
    )


def load_bindings(conn) -> tuple:
    """One Binding per object type, folding in every source_mapping that feeds it.

    An object type can be fed by more than one mapping (two systems, or two feeds
    from one system). Folding rules, each chosen so that adding a mapping can
    never make an instance look BETTER than it is:
      * provides — union. More feeds can only add facets.
      * latency  — the WORST of them. A weekly feed alongside a monthly one still
                   leaves you waiting on the monthly one for a complete picture.
      * paces    — true if ANY pacing mapping feeds it, so a non-pacing reference
                   feed cannot mask a pacing transactional one.
    """
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT ot.api_name AS object_type, ot.source_tier, sm.id AS mapping_id, "
        "       sm.latency_class, sm.paces, sm.provides "
        "  FROM object_type ot "
        "  LEFT JOIN source_mapping sm ON sm.object_type_id = ot.id "
        " ORDER BY ot.api_name"
    )

    folded: dict = {}
    for r in cur.fetchall():
        name = r["object_type"]
        tier = SourceTier(r["source_tier"])
        entry = folded.setdefault(
            name, {"tier": tier, "provides": set(), "latency": None,
                   "paces": False, "bound": False},
        )
        if r["mapping_id"] is None:
            continue    # LEFT JOIN found no mapping: declared but unbound
        entry["bound"] = True
        entry["provides"].update(r["provides"] or ())
        entry["paces"] = entry["paces"] or bool(r["paces"])
        if r["latency_class"]:
            lat = LatencyClass[r["latency_class"].upper()]
            if entry["latency"] is None or lat.value > entry["latency"].value:
                entry["latency"] = lat

    out = []
    for name, e in folded.items():
        # A declaration that names no facets still provides itself — otherwise a
        # pack-native object type could never satisfy a requirement.
        provides = e["provides"] or {name}
        out.append(Binding(
            object_type=name, tier=e["tier"], provides=frozenset(provides),
            bound=e["bound"], latency=e["latency"], paces=e["paces"],
        ))
    return tuple(out)
