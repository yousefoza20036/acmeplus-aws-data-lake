"""Light / Dark / System switch that a reload, a page change, a saved view and a shared link keep (v1.3.6).

Why: Streamlit's own menu (⋮ → Settings → Theme) remembers the choice per PAGE PATH (browser storage key
"stActiveTheme-<path>-v2"), so Light picked on /revenue is gone on / or /targets, which then follow the system theme.

How:
  ?theme=light|dark        our choice, in the URL (st.query_params) and in the session; no ?theme= = System.
  ?embed_options=light_theme|dark_theme
                           Streamlit's own link option: the page is DRAWN in that theme from the first moment (no
                           flash), with the normal toolbar and menu. Streamlit keeps it in the URL itself but drops it
                           on a page change, so a small script puts it back after every run (history.replaceState: no
                           reload).
  changing the switch      the page reloads once in the new theme (Streamlit can't change the theme of a page that
                           is already drawn); filters are in the link, so they stay.
  System                   no option in the link and Streamlit's per-path memory is cleared: the browser decides.
A link with only ?theme=light (typed by hand) gets one quick reload to add the option.
"""
from __future__ import annotations

import json
import uuid

import streamlit as st

PARAM = "theme"
SESSION = "theme_choice"
WIDGET = "w_theme"
LABELS = {"light": "Light", "dark": "Dark", "system": "System"}


def normalize(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in ("light", "dark") else "system"


def choice() -> str:
    """The viewer's choice: this session's, else the link's (?theme=), else System."""
    if SESSION in st.session_state:
        return normalize(st.session_state[SESSION])
    return normalize(st.query_params.get(PARAM))


def url_param(c: str | None = None) -> dict[str, str]:
    """What the link carries for the choice: {"theme": "dark"} or nothing (System)."""
    c = normalize(c if c is not None else choice())
    return {PARAM: c} if c != "system" else {}


def set_choice(c: str) -> None:
    st.session_state[SESSION] = normalize(c)
    sync_url()


def sync_url() -> None:
    """The URL's ?theme= always equals the choice (filters.write_url keeps it too)."""
    want = url_param().get(PARAM)
    if want and st.query_params.get(PARAM) != want:
        st.query_params[PARAM] = want
    elif not want and PARAM in st.query_params:
        del st.query_params[PARAM]


def _on_change() -> None:
    picked = st.session_state.get(WIDGET)
    if picked:                                           # a click on the selected one unselects it: keep the choice
        set_choice(next(k for k, v in LABELS.items() if v == picked))
    else:
        st.session_state[WIDGET] = LABELS[choice()]


def switch() -> None:
    """The sidebar switch. Call once per run, before the page."""
    if SESSION not in st.session_state:
        st.session_state[SESSION] = normalize(st.query_params.get(PARAM))
    if WIDGET not in st.session_state:
        st.session_state[WIDGET] = LABELS[choice()]
    st.sidebar.segmented_control("Theme", list(LABELS.values()), key=WIDGET, on_change=_on_change,
                                 width="stretch", help="Kept on reload and in shared links (?theme=). "
                                 "System = follow your browser / Windows setting.")
    sync_url()


def script(want: str, applied: str | None, nonce: str = "") -> str:
    """The page script for a choice (`applied` = the theme Streamlit draws now, st.context.theme.type)."""
    want = normalize(want)
    return f"""<script>/* theme {nonce} */
(function () {{
  var want = {json.dumps(want)}, applied = {json.dumps(applied or "")};
  var url = new URL(window.location.href);
  if (want === "system") {{
    url.searchParams.delete("embed_options");
    try {{ Object.keys(window.localStorage).forEach(function (k) {{
      if (k.indexOf("stActiveTheme") === 0) window.localStorage.removeItem(k); }}); }} catch (e) {{}}
  }} else {{
    url.searchParams.set("embed_options", want + "_theme");
  }}
  var desired = want !== "system" ? want
    : (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  var reload = applied !== "" && applied !== desired;
  if (reload) {{                                   /* never loop: at most one reload per target in 10 s */
    try {{
      var key = "acmeplus-theme-reload", last = JSON.parse(window.sessionStorage.getItem(key) || "{{}}");
      if (last.to === desired && Date.now() - last.at < 10000) reload = false;
      else window.sessionStorage.setItem(key, JSON.stringify({{to: desired, at: Date.now()}}));
    }} catch (e) {{}}
  }}
  if (reload) window.location.replace(url.href);
  else if (url.href !== window.location.href) window.history.replaceState(window.history.state, "", url.href);
}})();
</script>"""


def apply() -> None:
    """Put the page script on the page. Call LAST in the run (after the filters wrote the URL)."""
    try:
        applied = st.context.theme.type
    except Exception:
        applied = None
    st.html(script(choice(), applied, uuid.uuid4().hex[:8]), unsafe_allow_javascript=True)
