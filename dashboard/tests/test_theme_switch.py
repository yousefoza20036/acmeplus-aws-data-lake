"""v1.3.6: Light / Dark / System switch kept in the link (?theme=) and the session. Streamlit's own theme menu
remembers per page path, so a reload or another page showed the system (dark) theme again."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import themeswitch

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")


def _run(**params):
    at = AppTest.from_file(APP, default_timeout=180)
    for k, v in params.items():
        at.query_params[k] = v
    at.run()
    assert not at.exception
    return at


def _switch(at):
    return next(w for w in at.get("button_group") if w.label == "Theme")


def _qp(at, key):
    v = at.query_params.get(key)
    return v[0] if isinstance(v, list) else v


def _script(at):
    return at.get("html")[-1].proto.body


def test_no_param_follows_the_system(state_dir):
    at = _run()
    assert _switch(at).value == "System" and _qp(at, "theme") is None
    assert 'var want = "system"' in _script(at)


def test_a_link_with_theme_light_opens_light(state_dir):
    at = _run(theme="light")
    assert _switch(at).value == "Light" and _qp(at, "theme") == "light"
    assert 'var want = "light"' in _script(at)


def test_choose_dark_then_reload_is_still_dark(state_dir):
    at = _run()
    _switch(at).set_value("Dark").run()
    assert _qp(at, "theme") == "dark" and at.session_state["theme_choice"] == "dark"
    assert 'var want = "dark"' in _script(at)
    reloaded = _run(**{k: _qp(at, k) for k in at.query_params})              # a reload = a new session, same URL
    assert _switch(reloaded).value == "Dark" and 'var want = "dark"' in _script(reloaded)
    _switch(reloaded).set_value("System").run()
    assert _qp(reloaded, "theme") is None and 'var want = "system"' in _script(reloaded)


def test_the_filters_keep_the_theme_in_the_link(state_dir):
    at = _run(theme="dark", p="90d")
    assert _qp(at, "p") == "90d" and _qp(at, "theme") == "dark"


def test_bad_values_mean_system():
    assert themeswitch.normalize("DARK") == "dark" and themeswitch.normalize("blue") == "system"
    assert themeswitch.normalize(None) == "system" and themeswitch.url_param("system") == {}
    assert themeswitch.url_param("light") == {"theme": "light"}


@pytest.mark.parametrize("want,embed", [("light", "light_theme"), ("dark", "dark_theme")])
def test_page_script_for_light_and_dark(want, embed):
    js = themeswitch.script(want, "light", "n1")
    assert f'var want = "{want}"' in js and 'url.searchParams.set("embed_options", want + "_theme")' in js
    assert "history.replaceState" in js and "location.replace" in js
    assert "acmeplus-theme-reload" in js                     # at most one reload per target in 10 s: never a loop
    assert embed.startswith(want)


def test_page_script_for_system_clears_the_per_page_memory():
    js = themeswitch.script("system", "dark")
    assert 'url.searchParams.delete("embed_options")' in js and 'indexOf("stActiveTheme") === 0' in js
    assert "prefers-color-scheme: dark" in js
    assert 'applied = ""' in themeswitch.script("dark", None)     # unknown theme: never reload


def test_a_saved_view_carries_the_theme(state_dir, monkeypatch, tmp_path):
    import json
    monkeypatch.setenv("DASHBOARD_SAVED_VIEWS", str(tmp_path / "views.json"))
    from lib import filters
    monkeypatch.setattr(filters, "SAVED_VIEWS", tmp_path / "views.json")
    at = _run(theme="dark")
    at.text_input(key="w_view_name").set_value("Dark weekly")
    next(b for b in at.button if b.label == "Save current view").click().run()
    saved = json.loads((tmp_path / "views.json").read_text(encoding="utf-8"))
    views = saved.get("views", saved)
    assert views["Dark weekly"]["theme"] == "dark"
