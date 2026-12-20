"""Dashboard cards navigate to their bound screen via data-nav."""
import re
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_base_has_card_nav_click_handler():
    base = _read("aios/dashboard/templates/base.html")
    assert "closest('[data-nav]')" in base
    assert "data-nav" in base


def test_dashboard_cards_have_bound_targets():
    html = _read("aios/dashboard/templates/dashboard.html")
    targets = set(re.findall(r'data-nav="([^"]+)"', html))
    assert targets == {
        "/dashboard/agents",
        "/dashboard/billing",
        "/dashboard/conversations",
        "/dashboard/crm",
        "/dashboard/crm#goals",
        "/dashboard/missions",
        "/dashboard/whatsapp",
        "/dashboard/funnels/advisor",
    }
    # billing page is 404 unless billing_enabled: its card must not navigate when disabled
    assert '{% if billing_enabled %}data-nav="/dashboard/billing"{% endif %}' in html


def test_simple_home_cards_have_bound_targets():
    html = _read("aios/dashboard/templates/simple_home.html")
    targets = set(re.findall(r'data-nav="([^"]+)"', html))
    assert targets == {
        "/dashboard/simple/inbox",
        "/dashboard/simple/inbox?filter=human",
        "/dashboard/simple/assistants",
        "/dashboard/billing",
        "/dashboard/whatsapp",
        "/dashboard/simple/wizard",
    }
    # billing page is 404 unless billing_enabled: its card must not navigate when disabled
    assert '{% if billing_enabled %}data-nav="/dashboard/billing"{% endif %}' in html


def test_dashboard_templates_parse():
    env = Environment()
    for name in (
        "aios/dashboard/templates/base.html",
        "aios/dashboard/templates/dashboard.html",
        "aios/dashboard/templates/simple_home.html",
    ):
        env.parse(_read(name))
