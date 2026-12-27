"""Dashboard v1.1: reset fix, filter bar, 'what changed', partial periods, Deploy hidden, look & feel.
Every UI test clicks the real widgets with streamlit.testing.v1.AppTest (the filter bar is drawn by the page,
so AppTest sees it after every rerun)."""
import datetime as dt
import re
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from lib import charts, filters, kpis, theme
from lib.config import load_settings

DASH = Path(__file__).resolve().parent.parent
REPO = DASH.parent
APP = str(DASH / "app.py")
DEFAULT_URL = {"p": "all", "g": "week", "c": "none"}
FILTERED_URL = {"p": "30d", "g": "day", "c": "previous", "d.to_plan": "Basic Yearly", "d.method": "card",
                "x.method": "1", "dq": "flagged", "an": "1"}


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


def _url(at) -> dict:
    return {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in dict(at.query_params).items()}


def _context(at) -> str:
    return next(m.value for m in at.markdown if 'class="context-line"' in m.value)


def _popover_labels(at) -> list[str]:
    return [p.proto.popover.label for p in at.get("popover")]


def _metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


# ---------------------------------------------------------------- A1 reset
def test_reset_all_clears_store_url_and_widgets():
    unfiltered = _metric(_run(), "Revenue (TTV)")
    at = _run(params=FILTERED_URL)
    assert "3 filters" in _context(at)
    assert at.session_state["w_dim_to_plan"] == ["Basic Yearly"]
    assert _metric(at, "Revenue (TTV)") != unfiltered

    at.button(key="btn_reset").click().run()
    assert not at.exception, [e.value for e in at.exception]
    ss = at.session_state
    assert ss["fs"] == filters.default_store()                      # one source of truth: back to defaults
    assert _url(at) == DEFAULT_URL                                  # URL has only the defaults (no d.to_plan=...)
    assert "0 filters" in _context(at)                              # no active filters
    assert ss["w_dim_to_plan"] == [] and ss["w_dim_method"] == [] and ss["w_mode_method"] == "Include only"
    assert ss["w_preset"] == "all" and ss["w_gran"] == "week" and ss["w_cmp"] == "none"
    assert ss["w_dq_flagged"] is False and ss["w_anom"] is False
    assert not [b for b in at.button if str(b.key).startswith("chip_")]       # no chips left
    assert _metric(at, "Revenue (TTV)") == unfiltered                # the numbers are unfiltered again

    at.run()                                                         # and the old URL does not come back
    assert _url(at) == DEFAULT_URL and "0 filters" in _context(at)


def test_chip_removes_only_its_filter():
    at = _run(params=FILTERED_URL)
    chips = {b.label: b.key for b in at.button if str(b.key).startswith("chip_")}
    key = next(k for label, k in chips.items() if label.startswith("To plan"))
    at.button(key=key).click().run()
    fs = at.session_state["fs"]
    assert "to_plan" not in fs["dims"] and fs["dims"]["method"]["values"] == ["card"] and fs["dq"]["flagged"]
    assert "d.to_plan" not in _url(at) and _url(at)["d.method"] == "card"


def test_default_preset_is_all_time():
    at = _run()
    assert at.session_state["fs"]["preset"] == "all" and _url(at) == DEFAULT_URL
    assert "Range " in _context(at)
    assert filters.default_store()["preset"] == "all" and filters.DEFAULT_PRESET == "all"


# ---------------------------------------------------------------- A2 label overlap, A5 Deploy hidden
def test_labels_have_no_negative_margin():
    assert not re.search(r"margin[^;]*-\d", theme.CSS), "a negative margin makes labels overlap the next widget"
    assert "text-transform: uppercase" not in theme.CSS


def _config() -> dict:
    import tomllib
    return tomllib.loads((REPO / ".streamlit" / "config.toml").read_text(encoding="utf-8"))


def test_deploy_hidden_but_settings_menu_kept():
    cfg = _config()
    # "viewer" / "minimal" also remove Settings (the Light / Dark / System choice): not allowed
    assert cfg["client"]["toolbarMode"] not in ("viewer", "minimal")
    assert re.search(r'\[data-testid="stAppDeployButton"\]\s*\{\s*display:\s*none', theme.CSS)


def test_theme_follows_system_light_and_dark():
    cfg = _config()
    # a plain [theme] option (e.g. primaryColor) makes Streamlit use one fixed light theme and ignore dark mode
    plain = {k: v for k, v in cfg.get("theme", {}).items() if not isinstance(v, dict)}
    assert plain == {}, f"plain [theme] options break dark mode: {plain}"
    assert cfg["theme"]["light"]["primaryColor"] == "#1F5FBF"
    assert cfg["theme"]["dark"]["primaryColor"].startswith("#")


def test_compare_labels_fit():
    assert filters.COMPARES["none"] == "None" and max(len(v) for v in filters.COMPARES.values()) <= 22
    at = _run()
    assert at.selectbox(key="w_cmp").help                        # the tooltip explains the options


def test_sidebar_has_no_filters():
    at = _run()
    assert len(at.sidebar.multiselect) == 0 and len(at.sidebar.selectbox) == 0


# ---------------------------------------------------------------- A3 what changed
def test_what_changed_empty_state_then_coloured_bars():
    at = _run()
    assert any("needs a comparison" in i.value for i in at.info)
    at.button(key="btn_cmp_prev").click().run()
    assert not at.exception
    assert at.session_state["fs"]["compare"] == "previous"
    assert not any("needs a comparison" in i.value for i in at.info)


def test_movers_chart_colours_labels_and_order():
    mv = pd.DataFrame({"dimension": ["Country"] * 3, "value": ["EG", "SA", "AE"], "prev": [10, 20, 5],
                       "cur": [15, 12, 5], "change": [5.0, -8.0, 0.0], "change_pct": [0.5, -0.4, 0.0]})
    fig = charts.movers_chart(mv, kind="int")
    bar = fig.data[0]
    pal = theme.palette()
    assert [y.split(" · ")[0] for y in bar.y] == ["Country: EG", "Country: AE", "Country: SA"]   # biggest rise first
    assert list(bar.marker.color) == [pal["up"], pal["zero"], pal["down"]]       # green / grey / red
    assert all(t for t in bar.text) and bar.text[0].startswith("+")
    assert bar.y[0].endswith("+5 (+50%)") and "-8" in bar.y[2]                   # value label next to the name


# ---------------------------------------------------------------- A4 partial periods
def _ctx(lo, hi, common=(None, None), gran="week", hide=False):
    return SimpleNamespace(range=(lo, hi), common=common, gran=gran, state={"hide_partial": hide})


def test_partial_periods_are_marked_or_hidden():
    df = pd.DataFrame({"b": pd.to_datetime(["2026-06-29", "2026-07-06", "2026-07-13", "2026-07-20"]),
                       "y": [10.0, 70.0, 72.0, 30.0]})
    ctx = _ctx(dt.date(2026, 7, 1), dt.date(2026, 7, 22))     # starts mid-week, ends mid-week
    m = kpis.mark_partial(df, ctx)
    assert list(m["partial"]) == [True, False, False, True]
    assert len(kpis.apply_partial(df, _ctx(dt.date(2026, 7, 1), dt.date(2026, 7, 22), hide=True))) == 2
    # days outside the COMMON range of the datasets are partial too (e.g. usage starts 3 days before payments)
    days = pd.DataFrame({"b": pd.to_datetime(["2026-06-28", "2026-06-30", "2026-07-01", "2026-07-02"]), "y": 1.0})
    m = kpis.mark_partial(days, _ctx(dt.date(2026, 6, 28), dt.date(2026, 7, 2),
                                     common=(dt.date(2026, 7, 1), dt.date(2026, 7, 2)), gran="day"))
    assert list(m["partial"]) == [True, True, False, False]


def test_partial_segment_drawn_dotted_with_note():
    df = pd.DataFrame({"b": pd.to_datetime(["2026-06-29", "2026-07-06", "2026-07-13", "2026-07-20"]),
                       "y": [10.0, 70.0, 72.0, 30.0], "partial": [True, False, False, True]})
    fig = charts.line(df, "b", "y", kind="int", title="t")
    assert fig.layout.meta["partial"] is True
    assert any(getattr(t.line, "dash", None) == "dot" and "partial" in (t.name or "") for t in fig.data)


def test_hide_partial_toggle_in_app():
    at = _run(params={"p": "all", "g": "week", "c": "none", "hp": "1"})
    assert at.session_state["fs"]["hide_partial"] is True and at.session_state["w_hide_partial"] is True


# ---------------------------------------------------------------- B filter bar
def test_groups_come_from_semantic_yaml():
    s = load_settings()
    assert s.group("method") == "Payment" and s.group("country") == "Customer"
    assert s.group("promo_code") == "Marketing" and s.group("app_version") == "Product & usage"
    assert s.group("brand_new_column") == "Other" and s.groups[-1] == "Other"


def test_filters_not_used_by_page_are_greyed_out():
    at = _run("views/09_data_quality.py")
    ms = at.multiselect(key="w_dim_country")
    assert ms.disabled and "Greyed out" in (ms.help or "")
    at = _run("views/06_payments.py")
    assert not at.multiselect(key="w_dim_method").disabled           # payments have a method column


def test_group_popover_shows_active_count():
    at = _run(params=FILTERED_URL)
    labels = _popover_labels(at)
    assert "Payment (1)" in labels and "Customer (1)" in labels and "Data quality (1)" in labels


def test_select_all_and_clear_buttons():
    at = _run()
    at.button(key="sa_method").click().run()
    vals = at.session_state["fs"]["dims"]["method"]["values"]
    assert len(vals) >= 2
    at.button(key="cl_method").click().run()
    assert "method" not in at.session_state["fs"]["dims"]


def test_context_line_and_live_badge():
    text = _context(_run(params={"p": "all", "g": "month", "c": "previous", "d.country": "EG"}))
    assert "month" in text and "vs previous period" in text and "1 filter " in text and "data until" in text
    assert "DEMO DATA" in text


# ---------------------------------------------------------------- C / D look
def test_palette_and_number_formats():
    assert theme.ACCENT == "#1F5FBF" and theme.LIGHT["series"][0] == "#1F5FBF"
    for pal in (theme.LIGHT, theme.DARK):                             # green / red only for deltas
        assert pal["up"] not in pal["series"] and pal["down"] not in pal["series"]
    assert theme.fmt_value(750_000, "currency") == "$750k"
    assert theme.fmt_value(250_000, "int") == "250k"
    assert theme.fmt_value(0.042, "percent") == "4.2%"
    assert theme.fmt_value(39_800, "currency") == "$39.8k"
    assert theme.fmt_value(2_300_000, "currency") == "$2.3M"


def test_no_pages_folder_next_to_app():
    # a folder named "pages" next to app.py makes Streamlit open deep links in its old automatic mode
    assert not (DASH / "pages").exists() and (DASH / "views").is_dir()


def test_every_page_has_header_and_filter_bar():
    for page in sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py")):
        at = _run(page)
        assert any("page-answers" in m.value for m in at.markdown), page
        assert at.button(key="btn_reset") is not None
