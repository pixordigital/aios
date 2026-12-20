"""Conversations sidebars can be folded (declutter) and the choice persists."""
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_base_conversations_block_folds_and_persists():
    base = _read("aios/dashboard/templates/base.html")
    assert 'id="aios-chats-toggle"' in base
    assert 'aria-controls="aios-chats-body"' in base
    assert 'id="aios-chats-body"' in base
    assert "#aios-chats-wrap.folded #aios-chats-body{display:none}" in base
    assert "'aios_sidebar_chats_folded'" in base
    assert "applyChatsFold(localStorage.getItem(CHATS_FOLD_KEY) === '1')" in base
    assert "localStorage.setItem(CHATS_FOLD_KEY, folded ? '1' : '0')" in base


def test_simple_inbox_list_folds_and_persists():
    inbox = _read("aios/dashboard/templates/simple_inbox.html")
    assert 'id="inbox-fold-toggle"' in inbox
    assert 'id="inbox-grid"' in inbox
    assert 'id="inbox-conv-panel"' in inbox
    assert "#inbox-grid.folded{grid-template-columns:1fr !important}" in inbox
    assert "#inbox-grid.folded #inbox-conv-panel{display:none}" in inbox
    assert "'aios_inbox_list_folded'" in inbox
    assert "localStorage.setItem(KEY, folded ? '1' : '0')" in inbox


def test_templates_parse():
    env = Environment()
    for name in (
        "aios/dashboard/templates/base.html",
        "aios/dashboard/templates/simple_inbox.html",
    ):
        env.parse(_read(name))
