"""Pack-contributed HTTP surface.

Some packs need routes of their own — the supply-chain pack's closure link is
the first. Those routes must NOT be written into `app.py`, because core would
then name a domain, and the rule that has kept this design honest is that
`ontology_engine/` never does.

So packs register a router the same way they register domain functions: by an
import side effect. `load_packs()` already imports whatever `OE_PACKS` names, so
a pack that imports this module and decorates a router is mounted with no core
change and no core knowledge of what it contains.
"""

from fastapi import Header, Request

_ROUTERS: list = []


def register_router(router):
    """Decorator/registrar. Idempotent under a re-import of the same module."""
    if router not in _ROUTERS:
        _ROUTERS.append(router)
    return router


_PAGES: list = []


def register_page(path: str, title: str, description: str = ""):
    """A page a pack serves (from its own router) that the console should link
    to under "Tools". Core lists pages without knowing what any of them is,
    the same way it mounts routers: the twin page is the healthcare pack's,
    and core never names a ward."""
    page = {"path": path, "title": title, "description": description}
    if page not in _PAGES:
        _PAGES.append(page)
    return page


def registered_pages() -> tuple:
    return tuple(_PAGES)


def registered_routers() -> tuple:
    return tuple(_ROUTERS)


_MOUNTED: set = set()


def include_pack_routers(app) -> list:
    """Mount every registered router that is not already mounted.

    Called once at import, after `load_packs()` — which is all a deployment
    needs, because OE_PACKS is set before the process starts. It is idempotent
    and re-callable for the processes that import a pack LATER than `app`: test
    modules, notebooks, one-off scripts. Without that, importing a pack after
    the app leaves its routes silently absent and every request 404s, which
    looks like a routing bug rather than an ordering one.
    """
    mounted = []
    for router in _ROUTERS:
        # Keyed on the router's identity, not its prefix: two packs may both
        # mount at "" or share a prefix, and a prefix key would silently drop
        # the second one's routes.
        key = (id(app), id(router))
        if key in _MOUNTED:
            continue
        app.include_router(router)
        _MOUNTED.add(key)
        mounted.append(router.prefix or "/")
    return mounted


def current_claims(request: Request, authorization: str = Header(default=None)):
    """The core auth dependency, re-exported for pack routers.

    Imported lazily inside the call: `app` imports the packs, so a pack that
    imported `app` at module scope would close a cycle through a half-initialised
    module. By request time `app` is fully loaded, and packs get the identical
    authentication path rather than a second implementation that drifts.
    """
    from .app import current_claims as _impl
    return _impl(request, authorization)
