"""PWA assets + Pages proxy wiring.

Origin side tested live via ASGI; Pages Functions themselves have no local
runtime harness in this repo, so wiring (shared module, wrappers, sw
no-cache) is asserted structurally and verified post-deploy with curl.
"""
import json
import struct
from pathlib import Path

import pytest
from httpx import AsyncClient

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "aios" / "dashboard" / "static"
FUNCTIONS = ROOT / "website" / "functions"


def _png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def test_manifest_icons_exist_and_sizes_match():
    manifest = json.loads((STATIC / "manifest.webmanifest").read_text())
    assert manifest["start_url"] == "/dashboard"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        path = STATIC / Path(icon["src"]).name
        assert path.exists(), icon["src"]
        w, h = _png_size(path)
        assert (w, h) == tuple(int(x) for x in icon["sizes"].split("x"))


@pytest.mark.asyncio
async def test_sw_js_get_and_head(async_client: AsyncClient):
    r = await async_client.get("/sw.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/javascript")
    assert "aios-pwa" in r.text

    r = await async_client.head("/sw.js")
    assert r.status_code == 200
    assert r.content == b""
    assert r.headers["content-type"].startswith("application/javascript")


@pytest.mark.asyncio
async def test_manifest_served(async_client: AsyncClient):
    r = await async_client.get("/static/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/manifest+json")


def test_manifest_shortcuts_and_native_metadata():
    manifest = json.loads((STATIC / "manifest.webmanifest").read_text())
    assert manifest["id"] == "/dashboard"
    assert manifest["theme_color"] == "#08090b"
    urls = {s["url"] for s in manifest.get("shortcuts", [])}
    assert urls == {"/dashboard/agents", "/dashboard/conversations", "/dashboard/approvals"}
    purposes = {(i["sizes"], i.get("purpose")) for i in manifest["icons"]}
    assert ("512x512", "maskable") in purposes
    assert ("192x192", "maskable") in purposes


@pytest.mark.asyncio
async def test_offline_page_served(async_client: AsyncClient):
    r = await async_client.get("/static/offline.html")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "Sem conexão" in r.text


def test_native_behaviour_wiring():
    sw = (STATIC / "sw.js").read_text()
    assert "aios-pwa-v2" in sw
    assert "/static/offline.html" in sw
    assert 'request.mode === "navigate"' in sw

    base = (ROOT / "aios" / "dashboard" / "templates" / "base.html").read_text()
    login = (ROOT / "aios" / "dashboard" / "templates" / "login.html").read_text()
    # Registration query version must match CACHE_NAME (aios-pwa-v2):
    # pages.dev CDN caches /sw.js and serves stale script otherwise.
    assert "aios-pwa-v2" in sw
    assert "register('/sw.js?v=2')" in base
    assert "register('/sw.js?v=2')" in login
    assert 'content="#08090b"' in base  # dark native status bar, not brand green
    assert "beforeinstallprompt" in base
    assert "pwa-install" in base
    # Dismissal is a timestamp with 7-day expiry (legacy '1' = expired)
    assert "7 * 24 * 60 * 60 * 1000" in base
    assert "aios-pwa-install-dismissed') === '1'" not in base
    assert "display-mode: standalone" in base
    assert "overscroll-behavior-y: none" in base
    # Collapsed rail (desktop): main drops the 1560px cap and fills the width.
    assert ".sidebar.collapsed ~ .main { max-width: none; }" in base


def test_deploy_traps_guarded():
    # Trap 1: deploy from repo root uploads static only ("No Functions")
    # and project name is `abos`, not the `abos-e8i` subdomain. The
    # canonical script is the only sanctioned deploy path.
    script = (ROOT / "scripts" / "deploy-pages.sh").read_text()
    code = "\n".join(l for l in script.splitlines() if not l.lstrip().startswith("#"))
    assert 'cd "$ROOT/website"' in code
    assert "--project-name abos" in code
    assert "--project-name abos-e8i" not in code
    assert "pages deploy ." in code
    assert "pages deploy website" not in code

    # Trap 2: Pages routing strips the extension, so plain sw.js would
    # serve route /sw and /sw.js would fall through to static HTML.
    assert (FUNCTIONS / "sw.js.js").exists()
    assert not (FUNCTIONS / "sw.js").exists()


def test_pages_proxy_wiring():
    shared = (FUNCTIONS / "_shared" / "proxy.js").read_text()
    assert "https://178-105-181-38.sslip.io" in shared
    assert "x-forwarded-for" in shared
    wrappers = {
        "dashboard/[[path]].js": "../_shared/proxy.js",
        "api/[[path]].js": "../_shared/proxy.js",
        "static/[[path]].js": "../_shared/proxy.js",
        # Pages routing strips the extension: sw.js.js serves route /sw.js
        "sw.js.js": "./_shared/proxy.js",
    }
    for rel, imp in wrappers.items():
        text = (FUNCTIONS / rel).read_text()
        assert f'from "{imp}"' in text, rel
        assert "proxy(context" in text, rel
    assert "no-store" in (FUNCTIONS / "sw.js.js").read_text()
