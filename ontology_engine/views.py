"""Declarative views: declaring, validating, and reading screens-as-data.

The same trick that made the schema generator work, applied to the app layer.
A pack ships its screens the way it ships object types — rows — and the
console renders any declared view generically. Nothing here touches data:
views are METADATA, and the data behind a panel flows through the same
role-scoped reads as every other caller, so a view cannot be declared into
seeing more than its viewer may.

Validation happens at DECLARE time, loudly, like every other bad declaration
in this codebase: an unknown property in a column list must be one clear
sentence while an engineer is installing, not a broken screen at the client.
"""

from psycopg.rows import dict_row

from .errors import OntologyEngineError

LAYOUTS = ("queue", "board", "timeline", "detail")


class InvalidView(OntologyEngineError):
    """A view declaration that references things which do not exist, or a
    layout missing the column it renders by."""


def declare_view(conn, api_name: str, title: str, layout: str, panels: list,
                 pack_id: str = None, description: str = None) -> None:
    """Upsert one view and its panels. Idempotent: redeclaring replaces the
    view's panels wholesale, which is what a pack reload means everywhere else.

    Each panel is a dict:
        {"object_type": api_name, "columns": [prop | (prop, label), ...],
         "title": ..., "filters": {prop: default_or_None, ...},
         "actions": [action_api | (action_api, label), ...],
         "group_by": prop,      # board only — the lane column
         "time_column": prop,   # timeline only — the ordering timestamp
         "sort_by": prop, "sort_desc": bool}
    """
    if layout not in LAYOUTS:
        raise InvalidView(f"view {api_name!r}: layout must be one of {LAYOUTS}, "
                          f"not {layout!r}")
    if not panels:
        raise InvalidView(f"view {api_name!r} declares no panels")

    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "INSERT INTO view_type (api_name, title, layout, pack_id, description) "
        "VALUES (%s,%s,%s,%s,%s) "
        "ON CONFLICT (api_name) DO UPDATE SET title=EXCLUDED.title, "
        "layout=EXCLUDED.layout, pack_id=EXCLUDED.pack_id, "
        "description=EXCLUDED.description RETURNING id",
        (api_name, title, layout, pack_id, description))
    view_id = cur.fetchone()["id"]
    cur.execute("DELETE FROM view_panel WHERE view_type_id = %s", (view_id,))

    for position, panel in enumerate(panels):
        _declare_panel(cur, api_name, view_id, layout, position, panel)


def _declare_panel(cur, view_api, view_id, layout, position, panel) -> None:
    ot = cur.execute(
        "SELECT id, api_name FROM object_type WHERE api_name = %s",
        (panel.get("object_type"),)).fetchone()
    if ot is None:
        raise InvalidView(
            f"view {view_api!r}: panel {position} names object type "
            f"{panel.get('object_type')!r}, which is not in the registry")

    props = {r["api_name"] for r in cur.execute(
        "SELECT api_name FROM property WHERE object_type_id = %s",
        (ot["id"],)).fetchall()} | {"id"}

    def require(prop, what):
        if prop is not None and prop not in props:
            raise InvalidView(
                f"view {view_api!r}: panel {position} {what} {prop!r} is not a "
                f"property of {ot['api_name']!r}")

    columns = [c if isinstance(c, (list, tuple)) else (c, None)
               for c in (panel.get("columns") or [])]
    if not columns:
        raise InvalidView(f"view {view_api!r}: panel {position} declares no columns")
    for prop, _label in columns:
        require(prop, "column")

    group_by, time_column = panel.get("group_by"), panel.get("time_column")
    require(group_by, "group_by"); require(time_column, "time_column")
    require(panel.get("sort_by"), "sort_by")
    # A layout renders BY a column; declaring the layout without it is not a
    # style choice, it is a screen that cannot draw itself.
    if layout == "board" and not group_by:
        raise InvalidView(f"view {view_api!r}: a board panel needs group_by — "
                          "the lanes ARE that column")
    if layout == "timeline" and not time_column:
        raise InvalidView(f"view {view_api!r}: a timeline panel needs time_column")

    filters = panel.get("filters") or {}
    for prop in filters:
        require(prop, "filter")

    actions = [a if isinstance(a, (list, tuple)) else (a, None)
               for a in (panel.get("actions") or [])]
    for action_api, _label in actions:
        known = cur.execute("SELECT 1 FROM action_type WHERE api_name = %s",
                            (action_api,)).fetchone()
        if known is None:
            raise InvalidView(
                f"view {view_api!r}: panel {position} binds action "
                f"{action_api!r}, which is not in the registry")

    panel_id = cur.execute(
        "INSERT INTO view_panel (view_type_id, object_type_id, title, position, "
        "group_by, time_column, sort_by, sort_desc) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (view_id, ot["id"], panel.get("title"), position, group_by, time_column,
         panel.get("sort_by"), bool(panel.get("sort_desc", True)))).fetchone()["id"]

    for i, (prop, label) in enumerate(columns):
        cur.execute("INSERT INTO view_column (view_panel_id, property, position, label) "
                    "VALUES (%s,%s,%s,%s)", (panel_id, prop, i, label))
    for prop, default in filters.items():
        cur.execute("INSERT INTO view_filter (view_panel_id, property, default_value) "
                    "VALUES (%s,%s,%s)", (panel_id, prop, default))
    for i, (action_api, label) in enumerate(actions):
        cur.execute("INSERT INTO view_action (view_panel_id, action_api_name, label, "
                    "position) VALUES (%s,%s,%s,%s)", (panel_id, action_api, label, i))


# ── reading ──────────────────────────────────────────────────────────────────
def list_views(conn) -> list:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT api_name, title, layout, pack_id, description "
                "FROM view_type ORDER BY api_name")
    return cur.fetchall()


def get_view(conn, api_name: str):
    """The full definition the console renders from. Columns carry the
    registry's pii flag so a masked column renders as POLICY ('masked') rather
    than as absent data — the same convention the objects tab already holds."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT id, api_name, title, layout, description FROM view_type "
                "WHERE api_name = %s", (api_name,))
    view = cur.fetchone()
    if view is None:
        return None

    cur.execute(
        """SELECT p.id, p.title, p.position, p.group_by, p.time_column,
                  p.sort_by, p.sort_desc, o.api_name AS object_type
             FROM view_panel p JOIN object_type o ON o.id = p.object_type_id
            WHERE p.view_type_id = %s ORDER BY p.position""", (view["id"],))
    panels = cur.fetchall()

    for panel in panels:
        cur.execute(
            """SELECT c.property, COALESCE(c.label, c.property) AS label,
                      COALESCE(pr.pii_flag, false) AS pii
                 FROM view_column c
                 JOIN view_panel vp ON vp.id = c.view_panel_id
                 LEFT JOIN property pr ON pr.object_type_id = vp.object_type_id
                                      AND pr.api_name = c.property
                WHERE c.view_panel_id = %s ORDER BY c.position""", (panel["id"],))
        panel["columns"] = cur.fetchall()
        cur.execute("SELECT property, default_value, user_editable FROM view_filter "
                    "WHERE view_panel_id = %s ORDER BY property", (panel["id"],))
        panel["filters"] = cur.fetchall()
        cur.execute("SELECT action_api_name, COALESCE(label, action_api_name) AS label "
                    "FROM view_action WHERE view_panel_id = %s ORDER BY position",
                    (panel["id"],))
        panel["actions"] = cur.fetchall()
        del panel["id"]

    view["panels"] = panels
    del view["id"]
    return view
