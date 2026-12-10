"""Every static /dashboard href|action in templates must resolve to a route.

Regression guard from the 2026-12-10 404 sweep (agent bare link, run detail,
simple-inbox send, admin white-label/custom-domain, bare switch-org form).
Dynamic {{ }} segments count as single-segment wildcards; ?query ignored.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Dashboard router is mounted at /dashboard in main.py; its "" index route
# (the /dashboard root itself) is registered on the sub-app, not matched here.
ALLOW_UNMATCHED = {"/dashboard"}


def _routes() -> set[str]:
    routes = set()
    src = (ROOT / "aios/dashboard/app.py").read_text()
    for m in re.finditer(r'@router\.(?:get|post|put|delete|patch|api_route)\("([^"]+)"', src):
        routes.add("/dashboard" + m.group(1))
    for p in (ROOT / "aios/api").glob("*.py"):
        txt = p.read_text()
        pm = re.search(r'APIRouter\(prefix="([^"]+)"', txt)
        prefix = pm.group(1) if pm else "/api"
        for m in re.finditer(r'@router\.(?:get|post|put|delete|patch)\("([^"]*)"', txt):
            routes.add(prefix + m.group(1))
    return routes


def _segment_ok(a: str, b: str) -> bool:
    def wild(s: str) -> bool:
        return (s.startswith("{") and s.endswith("}")) or "{{" in s or "${" in s

    return a == b or wild(a) or wild(b)


def _matches(href: str, routes: set[str]) -> bool:
    href = href.split("?")[0].split("#")[0]
    href_segs = href.split("/")
    for route in routes:
        route_segs = route.split("/")
        if len(route_segs) == len(href_segs) and all(
            _segment_ok(h, r) for h, r in zip(href_segs, route_segs)
        ):
            return True
    return False


def test_all_template_hrefs_resolve_to_routes():
    routes = _routes()
    bad = []
    for tpl in (ROOT / "aios/dashboard/templates").rglob("*.html"):
        for m in re.finditer(r'(?:href|action)="(/[^"]*)"', tpl.read_text(errors="replace")):
            url = m.group(1)
            if url.startswith("//") or url.startswith("/static"):
                continue
            if url.split("?")[0] in ALLOW_UNMATCHED:
                continue
            if not _matches(url, routes):
                bad.append(f"{url} ({tpl.name})")
    assert not bad, "dead dashboard links (404):\n" + "\n".join(sorted(set(bad)))
