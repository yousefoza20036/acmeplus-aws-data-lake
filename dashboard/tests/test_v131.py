"""v1.3.1: Notes removed completely, My board unchanged, no overlapping input hints, no "e+" on any page."""
import importlib
import re
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from lib import board, charts, theme
from lib import state_store as S

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py"))
BOARD = "views/12_my_board.py"


def _run(page=None, params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


# ---------------------------------------------------------------- Notes are gone
def test_no_notes_page_module_or_state():
    assert not any("notes" in p for p in PAGES)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("lib.notes")
    assert "notes" not in S.NAMES
    with pytest.raises(ValueError):
        S.path("notes")
    src = (DASH / "app.py").read_text(encoding="utf-8")
    assert "notes" not in src.lower()


def test_no_note_markers_on_time_charts(state_dir):
    (state_dir / "notes.json").write_text('{"schema_version": 1, "items": [{"id": "n1", "date": "2026-07-15", '
                                          '"text": "old note", "color": "blue"}]}', encoding="utf-8")
    df = pd.DataFrame({"b": pd.to_datetime(["2026-07-06", "2026-07-13", "2026-07-20"]), "y": [1.0, 2.0, 3.0]})
    fig = charts.line(df, "b", "y", kind="int", title="t")
    assert "ts" not in (fig.layout.meta or {})
    at = _run(params={"p": "all", "g": "week", "c": "none"})                  # a leftover notes.json is ignored
    assert not any("old note" in str(c.proto) for c in at.get("plotly_chart"))
    for name in ("set_gran", "reset_gran", "is_time", "_GRAN"):
        assert not hasattr(charts, name)


def test_readme_mentions_no_notes_feature():
    readme = (DASH.parent / "README.md").read_text(encoding="utf-8")
    assert "Chart notes" not in readme and "notes.json" not in readme and "Tools → Notes" not in readme


# ---------------------------------------------------------------- My board still works
def test_board_pin_reorder_open_unpin(state_dir):
    at = _run()
    at.button(key="pin:overview:revenue_ttv:go").click().run()
    at.switch_page("views/03_subscribers.py")
    at.run()
    at.button(key="pin:subscribers:net_adds:go").click().run()
    pins = board.load()
    assert [p["chart"] for p in pins] == ["revenue_ttv", "net_adds"]
    at.switch_page(BOARD)
    at.run()
    at.button(key=f"board:{pins[1]['id']}:up").click().run()                   # reorder
    assert [p["chart"] for p in board.load()] == ["net_adds", "revenue_ttv"]
    links = [e.proto for e in at.get("page_link") if e.proto.label == "Open on its page"]
    assert len(links) == 2 and links[0].page == "subscribers" and all(x.page_script_hash for x in links)
    at.button(key=f"board:{pins[0]['id']}:remove").click().run()               # unpin
    assert [p["chart"] for p in board.load()] == ["net_adds"]
    assert not at.exception


# ---------------------------------------------------------------- input hints
def test_input_instructions_hidden_everywhere():
    assert re.search(r'\[data-testid="InputInstructions"\]\s*\{\s*display:\s*none', theme.CSS)


@pytest.mark.parametrize("page, prefix", [("views/14_targets.py", "target:new:"), ("views/15_watch_rules.py",
                                                                                     "rule:new:")])
def test_editors_are_forms_with_one_submit_button(state_dir, page, prefix):
    at = _run(page)
    names = [t for t in at.text_input if str(t.key).startswith(prefix)]
    assert len(names) == 1 and names[0].form_id == f"{prefix}form"              # typed text applies only on Save
    submits = [b for b in at.button if str(b.key).startswith(prefix)]
    assert [b.key for b in submits] == [f"{prefix}save"]


# ---------------------------------------------------------------- no scientific notation anywhere
def test_no_scientific_notation_on_any_page(state_dir):
    S.save("targets", [{"id": "t1", "name": "Huge", "kpi": "revenue", "value": 1e7, "from": "2026-07-01",
                        "to": "2026-07-31", "direction": "higher"},
                       {"id": "t2", "name": "Tiny", "kpi": "revenue", "value": 0.01, "from": "2026-07-01",
                        "to": "2026-07-31", "direction": "higher"}])
    S.save("watch_rules", [{"id": "r1", "name": "Big", "kpi": "revenue", "op": "<", "threshold": 1e7,
                            "on": "range", "enabled": True}])
    at = _run()
    sci = re.compile(r"\d[eE][+-]\d")
    for page in PAGES:
        at.switch_page(page)
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
        shown = [m.value for m in at.markdown] + [c.value for c in at.caption] + [str(m.value) for m in at.metric]
        bad = [s for s in shown if sci.search(re.sub(r"<style>.*?</style>", "", s, flags=re.S))]
        assert not bad, (page, bad[:3])
