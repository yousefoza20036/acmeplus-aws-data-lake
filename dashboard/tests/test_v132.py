"""v1.3.2 hotfix: every page renders with tools in use, with a copy of the real state files, and after the lib code
changed under a running dashboard (the cause of the v1.3.1 crashes on Overview and Watch rules)."""
import hashlib
import shutil
import sys
import types
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import board, targets, watch
from lib import filters as F

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py"))
REAL_STATE = DASH / "state"
REAL_VIEWS = DASH / "saved_views.json"


def _ok(at, page):
    assert not at.exception, (page, [e.value for e in at.exception])
    assert not at.error, (page, [e.value for e in at.error])


def _all_pages(params=None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=180)
    for k, v in (params or {"p": "all", "g": "week", "c": "none"}).items():
        at.query_params[k] = v
    at.run()
    _ok(at, "start")
    for page in PAGES:
        at.switch_page(page)
        at.run()
        _ok(at, page)
    return at


# ---------------------------------------------------------------- populated state (demo data)
def test_every_page_renders_with_populated_state(populated_state):
    at = _all_pages()
    assert len(PAGES) == 14
    assert len(board.load()) == 2 and len(watch.load()) == 2
    items = targets.load()                                         # the old-shape target was converted
    assert len(items) == 3 and sum(t["kpi"] == "revenue" for t in items) == 2
    assert set(F.load_saved_views()) == {"Last 90 days by week", "Egypt monthly"}
    at.switch_page("views/01_overview.py")
    at.run()
    lines = [m.value for m in at.markdown if '<div class="target-line"' in m.value]
    assert len(lines) == 3 and any("&lt;b&gt;Q4&lt;/b&gt;" in x for x in lines)
    assert any(e.label.startswith("Watch: ") for e in at.expander)


def test_saved_views_open_with_populated_state(populated_state):
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert set(at.selectbox(key="w_view_pick").options) >= {"Last 90 days by week", "Egypt monthly"}
    at.selectbox(key="w_view_pick").set_value("Egypt monthly").run()
    at.button(key="btn_load_view").click().run()
    _ok(at, "load view")
    assert at.session_state["fs"]["granularity"] == "month"          # the saved view was applied
    at.switch_page("views/14_targets.py")
    at.run()
    _ok(at, "targets after loading a view")


# ---------------------------------------------------------------- a copy of the real state files
def _digest(folder: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.glob("*.json"))}


@pytest.mark.skipif(not list(REAL_STATE.glob("*.json")), reason="no real state files on this PC (e.g. in CI)")
def test_every_page_renders_with_a_copy_of_the_real_state(tmp_path, monkeypatch):
    before = _digest(REAL_STATE)
    for f in REAL_STATE.glob("*.json"):
        shutil.copy2(f, tmp_path / f.name)
    views = tmp_path / "saved_views.json"
    if REAL_VIEWS.exists():
        shutil.copy2(REAL_VIEWS, views)
    monkeypatch.setenv("DASHBOARD_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(F, "SAVED_VIEWS", views)
    _all_pages()
    assert _digest(REAL_STATE) == before                             # the real files were only copied, never changed


# ---------------------------------------------------------------- lib code changed under a running dashboard
def _own_modules() -> dict:
    venv = str(DASH / ".venv")
    return {n: m for n, m in sys.modules.items()
            if n != "__main__" and str(getattr(m, "__file__", "") or "").startswith(str(DASH))
            and not str(m.__file__).startswith(venv)}


@pytest.fixture()
def restore_modules():
    """The app may re-import our modules; put the originals back so the other tests keep using the same objects."""
    saved = _own_modules()
    yield
    for n in list(_own_modules()):
        sys.modules.pop(n, None)
    sys.modules.update(saved)


def test_pages_survive_old_lib_code_in_memory(populated_state, restore_modules):
    """What happened after v1.3.1 was pulled while the dashboard kept running: the pages (always read from disk)
    called the OLD lib/targets.py still in memory. The app now notices the changed file and loads the new code."""
    old = types.ModuleType("lib.targets")
    old.__file__ = targets.__file__
    old._loaded_mtime = 0.0                                          # loaded long before the file changed

    def evaluate_all(ctx, summary, series, items=None):              # the v1.3 signature
        raise AssertionError("old code was used")
    old.evaluate_all = evaluate_all
    sys.modules["lib.targets"] = old
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _ok(at, "views/01_overview.py")
    assert any("new version is now loaded" in t.value for t in at.toast)
    at.switch_page("views/15_watch_rules.py")
    at.run()
    _ok(at, "views/15_watch_rules.py")
    new = sys.modules["lib.targets"]
    assert new is not old and hasattr(new, "save_target")


def test_no_reload_when_nothing_changed(state_dir):
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    before = {n: id(m) for n, m in _own_modules().items()}
    at.run()
    after = {n: id(m) for n, m in _own_modules().items()}
    assert {n: before[n] for n in before if n in after} == {n: after[n] for n in before if n in after}
    assert sys.modules["lib.targets"]._loaded_mtime is not None       # stamped after a run
