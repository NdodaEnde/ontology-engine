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


class NoSuchView(OntologyEngineError):
    """Deleting a view that does not exist. Its own type so the HTTP layer
    answers 404 rather than 400 — the request was well-formed, the thing is
    absent."""


class NotYours(OntologyEngineError):
    """An attempt to overwrite or delete a view someone else owns — including
    a pack's (owner NULL), which no user owns and only a pack reload replaces.
    Distinct from InvalidView because the HTTP layer answers 403, not 400: the
    declaration may be perfectly well formed.

    ITS MESSAGE NAMES NO OWNER. "belongs to user 'alice'" would disclose the
    existence and owner of a private view — the very information get_view's
    404 posture refuses to give away."""


# User-saved views live under this prefix; everything outside it is the packs'
# and the deployment's namespace. The rule is what makes name-squatting a pack
# view impossible: pack.load() can never collide with a name a user was
# allowed to create, so an unprivileged POST cannot abort a pack upgrade.
USER_VIEW_PREFIX = "my_"


def declare_view(conn, api_name: str, title: str, layout: str, panels: list,
                 pack_id: str = None, description: str = None,
                 owner: str = None, visibility: str = "shared") -> None:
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

    if owner is not None and not api_name.startswith(USER_VIEW_PREFIX):
        raise InvalidView(
            f"user-saved view names must start with {USER_VIEW_PREFIX!r} — "
            "everything else is the packs' and the deployment's namespace")

    cur = conn.cursor(row_factory=dict_row)
    # Ownership is enforced BY THE STATEMENT, not by a prior read: the upsert's
    # DO UPDATE fires only when the existing row's owner matches, so two
    # concurrent declarers cannot both pass a check and then overwrite each
    # other — the race the old SELECT-then-upsert left open. No row back means
    # someone else holds the name; the refusal names NO owner (see NotYours).
    cur.execute(
        "INSERT INTO view_type (api_name, title, layout, pack_id, description, "
        "owner, visibility) VALUES (%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (api_name) DO UPDATE SET title=EXCLUDED.title, "
        "layout=EXCLUDED.layout, pack_id=EXCLUDED.pack_id, "
        "description=EXCLUDED.description, visibility=EXCLUDED.visibility "
        "WHERE view_type.owner IS NOT DISTINCT FROM EXCLUDED.owner "
        "RETURNING id",
        (api_name, title, layout, pack_id, description, owner, visibility))
    row = cur.fetchone()
    if row is None:
        raise NotYours(f"view name {api_name!r} is not available")
    view_id = row["id"]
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
    # a chart panel aggregates instead of listing, so columns are optional there
    if not columns and not panel.get("chart"):
        raise InvalidView(f"view {view_api!r}: panel {position} declares no columns")
    for prop, _label in columns:
        require(prop, "column")

    group_by, time_column = panel.get("group_by"), panel.get("time_column")
    end_column = panel.get("end_column")
    require(group_by, "group_by"); require(time_column, "time_column")
    require(end_column, "end_column")
    if end_column and not time_column:
        raise InvalidView(f"view {view_api!r}: end_column needs a time_column to span from")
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

    # chart: {"kind": bar|line, "dimension": prop, "agg": count|sum,
    #         "value": prop (sum only), "bucket": day|week|month (time dims)}
    chart = panel.get("chart") or {}
    if chart:
        if chart.get("kind") not in ("bar", "line"):
            raise InvalidView(f"view {view_api!r}: chart kind must be bar or line")
        # require() skips None by design (absent optional column), so absence
        # must be refused HERE — otherwise the INSERT dies on the CHECK
        # constraint as an unmapped 500 instead of one clear sentence.
        if not chart.get("dimension"):
            raise InvalidView(f"view {view_api!r}: a chart needs a dimension")
        require(chart.get("dimension"), "chart dimension")
        agg = chart.get("agg", "count")
        if agg not in ("count", "sum"):
            raise InvalidView(f"view {view_api!r}: chart agg must be count or sum")
        if agg == "sum":
            require(chart.get("value"), "chart value")
            if not chart.get("value"):
                raise InvalidView(f"view {view_api!r}: chart agg=sum needs a value column")
        dim_type = cur.execute(
            "SELECT data_type FROM property WHERE object_type_id=%s AND api_name=%s",
            (ot["id"], chart.get("dimension"))).fetchone()
        is_time = dim_type is not None and dim_type["data_type"] in ("date", "timestamp")
        if chart.get("bucket") and not is_time:
            raise InvalidView(
                f"view {view_api!r}: chart bucket needs a date/timestamp "
                f"dimension, and {chart['dimension']!r} is not one")
        if chart["kind"] == "line" and not is_time:
            raise InvalidView(
                f"view {view_api!r}: a line chart is a shape over TIME — "
                f"{chart.get('dimension')!r} is not a date/timestamp; use bar")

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
        "group_by, time_column, end_column, sort_by, sort_desc, "
        "chart_kind, chart_dimension, chart_agg, chart_value, chart_bucket) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (view_id, ot["id"], panel.get("title"), position, group_by, time_column,
         end_column, panel.get("sort_by"), bool(panel.get("sort_desc", True)),
         chart.get("kind"), chart.get("dimension"), chart.get("agg", "count"),
         chart.get("value"), chart.get("bucket"))).fetchone()["id"]

    for i, (prop, label) in enumerate(columns):
        cur.execute("INSERT INTO view_column (view_panel_id, property, position, label) "
                    "VALUES (%s,%s,%s,%s)", (panel_id, prop, i, label))
    for prop, default in filters.items():
        cur.execute("INSERT INTO view_filter (view_panel_id, property, default_value) "
                    "VALUES (%s,%s,%s)", (panel_id, prop, default))
    for i, (action_api, label) in enumerate(actions):
        cur.execute("INSERT INTO view_action (view_panel_id, action_api_name, label, "
                    "position) VALUES (%s,%s,%s,%s)", (panel_id, action_api, label, i))


def delete_view(conn, api_name: str, owner: str) -> None:
    """Delete one of YOUR views. A pack view (owner NULL) is nobody's to
    delete — it returns on the next pack load anyway, so allowing it would
    only manufacture drift between deployments.

    The DELETE carries the owner predicate, so check and mutation are one
    atomic statement; the follow-up read only decides which refusal to give.
    Another user's PRIVATE view answers NoSuchView — its existence is not the
    caller's to learn through a delete probe any more than through a GET."""
    if owner is None:
        raise NotYours("deleting requires an owner")
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("DELETE FROM view_type WHERE api_name = %s AND owner = %s",
                (api_name, owner))
    if cur.rowcount == 1:
        return
    row = cur.execute("SELECT owner, visibility FROM view_type WHERE api_name = %s",
                      (api_name,)).fetchone()
    if row is None:
        raise NoSuchView(f"no view {api_name!r}")
    if row["owner"] is None:
        raise NotYours(f"view {api_name!r} belongs to a pack")
    if row["visibility"] == "shared":
        raise NotYours(f"view {api_name!r} belongs to user {row['owner']!r}")
    raise NoSuchView(f"no view {api_name!r}")   # private: not the caller's to learn


def _visible(username):
    """WHERE fragment + params: pack views and shared views for everyone,
    private views only for their owner."""
    return ("(owner IS NULL OR visibility = 'shared' OR owner = %s)",
            (username or "",))


# ── reading ──────────────────────────────────────────────────────────────────
def list_views(conn, username: str = None) -> list:
    where, params = _visible(username)
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT api_name, title, layout, pack_id, description, owner, "
                f"visibility FROM view_type WHERE {where} ORDER BY api_name",
                params)
    return cur.fetchall()


def get_view(conn, api_name: str, username: str = None):
    """The full definition the console renders from. Columns carry the
    registry's pii flag so a masked column renders as POLICY ('masked') rather
    than as absent data — the same convention the objects tab already holds."""
    where, params = _visible(username)
    cur = conn.cursor(row_factory=dict_row)
    # A private view of ANOTHER user answers exactly like a view that does not
    # exist — its name is not information this caller is owed.
    cur.execute("SELECT id, api_name, title, layout, description, owner, "
                f"visibility FROM view_type WHERE api_name = %s AND {where}",
                (api_name, *params))
    view = cur.fetchone()
    if view is None:
        return None

    cur.execute(
        """SELECT p.id, p.title, p.position, p.group_by, p.time_column,
                  p.end_column, p.sort_by, p.sort_desc, o.api_name AS object_type,
                  p.chart_kind, p.chart_dimension, p.chart_agg, p.chart_value,
                  p.chart_bucket
             FROM view_panel p JOIN object_type o ON o.id = p.object_type_id
            WHERE p.view_type_id = %s ORDER BY p.position""", (view["id"],))
    panels = cur.fetchall()
    for p in panels:
        p["chart"] = ({"kind": p["chart_kind"], "dimension": p["chart_dimension"],
                       "agg": p["chart_agg"], "value": p["chart_value"],
                       "bucket": p["chart_bucket"]}
                      if p["chart_kind"] else None)
        for k in ("chart_kind", "chart_dimension", "chart_agg", "chart_value",
                  "chart_bucket"):
            del p[k]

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
