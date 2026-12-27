"""v1.3 F1 My board + the shared state store (G5), namespaced keys (G2) and filter isolation (G3)."""
import json
import threading
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import board, catalog
from lib import state_store as S

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
BOARD = "views/12_my_board.py"


def _run(page=None, params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    _ok(at)
    return at


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]


def _url(at) -> dict:
    return {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in dict(at.query_params).items()}


def _pin(chart, **kw):
    p = {"id": S.new_id(), "chart": chart, "title": kw.pop("title", chart), "page": kw.pop("page", "overview"),
         "filters": kw.pop("filters", "follow"), "settings": kw.pop("settings", {})}
    p.update(kw)
    return p


def _captions(at) -> str:
    return " ".join(c.value for c in at.caption)


# ---------------------------------------------------------------- G5 state store
def test_missing_file_is_empty(state_dir):
    assert board.load() == []


def test_corrupted_file_is_renamed_warned_and_empty(state_dir):
    (state_dir / "board.json").write_text("{not json", encoding="utf-8")
    assert board.load() == []
    assert not (state_dir / "board.json").exists()
    assert len(list(state_dir.glob("board.json.broken-*"))) == 1
    assert "could not be read" in S.last_warning("board")


@pytest.mark.parametrize("content", ['[1, 2]', '{"schema_version": 99, "items": []}', '{"items": "x"}'])
def test_wrong_shape_or_newer_version_is_quarantined(state_dir, content):
    (state_dir / "board.json").write_text(content, encoding="utf-8")
    assert board.load() == []
    assert list(state_dir.glob("board.json.broken-*"))


def test_invalid_items_dropped_unknown_keys_ignored(state_dir):
    good = _pin("mrr", page="revenue")
    good["future_field"] = {"anything": 1}
    S.save("board", [good, {"id": "no spaces!", "chart": "mrr"}, "not a dict", {"chart": "mrr"}])
    items = board.load()
    assert [p["id"] for p in items] == [good["id"]] and "future_field" not in items[0]
    assert "3 invalid entries" in S.last_warning("board")


def test_save_is_atomic_and_versioned(state_dir):
    S.save("board", [_pin("mrr")])
    raw = json.loads((state_dir / "board.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == S.SCHEMA_VERSION and len(raw["items"]) == 1
    assert not list(state_dir.glob("*.tmp-*"))                     # the temp file was renamed, nothing left over


def test_parallel_updates_lose_nothing(state_dir):
    def add(i):
        S.update("board", board.validate, lambda items: items.append(_pin("mrr", title=f"t{i}")))
    threads = [threading.Thread(target=add, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(p["title"] for p in board.load()) == sorted(f"t{i}" for i in range(20))


# ---------------------------------------------------------------- catalog
def test_catalog_has_the_trend_charts_and_no_one_off_visuals():
    assert len(catalog.CATALOG) >= 20
    for cid in ("rev_waterfall", "sub_sankey", "rev_calendar", "pay_calendar", "ret_heatmap", "rev_treemap"):
        assert cid not in catalog.CATALOG
    assert all(d.page in catalog.PAGE_FILES for d in catalog.CATALOG.values())


def test_every_page_trend_chart_has_a_pin_button(state_dir):
    at = _run("views/03_subscribers.py")
    keys = {b.key for b in at.button}
    for cid in ("sub_base", "sub_flows", "net_adds", "sub_reasons", "sub_instant"):
        assert f"pin:subscribers:{cid}:go" in keys


# ---------------------------------------------------------------- F1 pin / unpin / reorder / rename (real clicks)
def test_pin_from_page_then_board_shows_it(state_dir):
    at = _run()
    at.text_input(key="pin:overview:revenue_ttv:title").input("My revenue").run()
    at.button(key="pin:overview:revenue_ttv:go").click().run()
    _ok(at)
    pins = board.load()
    assert len(pins) == 1 and pins[0]["chart"] == "revenue_ttv" and pins[0]["filters"] == "follow"
    assert pins[0]["title"] == "My revenue"
    at.switch_page(BOARD)
    at.run()
    _ok(at)
    assert at.text_input(key=f"board:{pins[0]['id']}:title").value == "My revenue"


def test_reorder_rename_remove(state_dir):
    a, b, c = _pin("mrr", page="revenue"), _pin("net_adds", page="subscribers"), _pin("success_rate", page="payments")
    S.save("board", [a, b, c])
    at = _run(BOARD)
    assert at.button(key=f"board:{a['id']}:up").disabled and at.button(key=f"board:{c['id']}:down").disabled
    at.button(key=f"board:{c['id']}:up").click().run()
    _ok(at)
    assert [p["id"] for p in board.load()] == [a["id"], c["id"], b["id"]]
    at.text_input(key=f"board:{b['id']}:title").input("Renamed").run()
    assert next(p for p in board.load() if p["id"] == b["id"])["title"] == "Renamed"
    at.button(key=f"board:{a['id']}:remove").click().run()
    _ok(at)
    assert [p["id"] for p in board.load()] == [c["id"], b["id"]]


def test_empty_board_message(state_dir):
    at = _run(BOARD)
    assert any("Nothing pinned yet" in i.value for i in at.info)


# ---------------------------------------------------------------- follow vs frozen
def test_follow_and_frozen_filters(state_dir):
    at = _run(params={"p": "all", "g": "month", "c": "none", "d.country": "EG"})
    at.radio(key="pin:overview:revenue_ttv:mode").set_value("Freeze current filters").run()
    at.button(key="pin:overview:revenue_ttv:go").click().run()
    frozen = board.load()[0]
    assert frozen["filters"]["d.country"] == "EG" and frozen["filters"]["g"] == "month"

    follow = _pin("revenue_ttv")
    ctx = at.session_state["_ctx"]
    f_ctx, _ = board.pin_ctx(follow, ctx)
    z_ctx, lost = board.pin_ctx(frozen, ctx)
    assert f_ctx is ctx                                          # follow = the global filters as they are now
    assert z_ctx.state["dims"] == {"country": {"values": ["EG"], "mode": "include"}} and lost == 0
    assert z_ctx.state["granularity"] == "month" and z_ctx is not ctx


def test_frozen_value_that_no_longer_exists_is_reported(state_dir):
    S.save("board", [_pin("revenue_ttv", filters={"p": "all", "g": "week", "c": "none", "d.country": "EG|ZZ"})])
    at = _run(BOARD)
    assert "1 frozen filter value no longer exists" in _captions(at)


def test_settings_of_a_split_chart_are_restored(state_dir):
    pin = _pin("revenue_ttv", settings={"split": "country", "view": "Small multiples"})
    S.save("board", [pin])
    at = _run(BOARD)
    assert at.selectbox(key=f"board:{pin['id']}:split_revenue_ttv").value == "country"
    assert at.radio(key=f"board:{pin['id']}:view_revenue_ttv").value == "Small multiples"


def test_unavailable_pins_show_a_card_not_a_crash(state_dir):
    gone = _pin("chart_that_was_deleted")
    bad_col = _pin("explorer", page="explorer", spec={"ds": "payments_daily", "measure": "no_such_column", "agg": "sum",
                                                      "dims": ["country"], "chart": "bar", "top": 0, "sort": "value_desc"})
    bad_ds = _pin("explorer", page="explorer", spec={"ds": "dropped_table", "measure": "ttv", "agg": "sum",
                                                     "dims": [], "chart": "bar", "top": 0, "sort": "value_desc"})
    S.save("board", [gone, bad_col, bad_ds])
    at = _run(BOARD)
    assert _captions(at).count("no longer available") == 3
    at.button(key=f"board:{gone['id']}:remove").click().run()
    _ok(at)
    assert len(board.load()) == 2


def test_explorer_pin_round_trip(state_dir):
    at = _run("views/11_explorer.py")
    at.button(key="pin:explorer:explorer:go").click().run()
    _ok(at)
    pin = board.load()[0]
    assert pin["chart"] == "explorer" and pin["spec"]["ds"] and isinstance(pin["spec"]["dims"], list)
    at.switch_page(BOARD)
    at.run()
    _ok(at)
    assert "no longer available" not in _captions(at)


# ---------------------------------------------------------------- G2 same chart twice, G3 global filters untouched
def test_same_chart_twice_on_board_and_on_its_page(state_dir):
    S.save("board", [_pin("revenue_ttv"), _pin("revenue_ttv", filters={"p": "30d", "g": "day", "c": "none"}),
                     _pin("success_rate", page="payments")])
    at = _run(BOARD)                                     # DuplicateWidgetID would be an exception here
    at.switch_page("views/01_overview.py")
    at.run()
    _ok(at)


def test_board_actions_never_change_global_filters_or_url(state_dir):
    params = {"p": "90d", "g": "week", "c": "none", "d.method": "card"}
    at = _run(params=params)
    fs, url = json.dumps(at.session_state["fs"], default=str), _url(at)
    at.radio(key="pin:overview:revenue_ttv:mode").set_value("Freeze current filters").run()
    at.button(key="pin:overview:revenue_ttv:go").click().run()
    at.switch_page(BOARD)
    at.run()
    pid = board.load()[0]["id"]
    at.selectbox(key=f"board:{pid}:split_revenue_ttv").set_value("country").run()
    at.text_input(key=f"board:{pid}:title").input("x").run()
    _ok(at)
    assert json.dumps(at.session_state["fs"], default=str) == fs and _url(at) == url


def test_board_full_refuses_more_pins(state_dir, monkeypatch):
    monkeypatch.setattr(board, "MAX_PINS", 2)
    assert board.add_pin("revenue", "mrr", "a", frozen=False) and board.add_pin("revenue", "mrr", "b", frozen=False)
    assert board.add_pin("revenue", "mrr", "c", frozen=False) is None
    assert [p["title"] for p in board.load()] == ["a", "b"]
