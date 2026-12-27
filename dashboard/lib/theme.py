"""One palette, one number format, one Plotly look for every chart (light + dark).

Palette rules (v1.1):
  * accent blue #1F5FBF (primary colour, single-series charts, links)
  * green / red ONLY for good / bad changes (delta arrows, 'what changed' bars)
  * neutral greys for axes, grids, 'Other', comparison lines
  * categories (split / stacked charts): a 5-colour set led by the accent blue, checked for colour-blind
    separation and contrast in light and dark (dataviz validate_palette.js: all checks PASS); no green / red.
More than 5 series: the top 4 + one grey "Other".
"""
from __future__ import annotations

import html
import math

import streamlit as st

ACCENT = "#1F5FBF"
UP, DOWN, ZERO = "#15803D", "#B91C1C", "#9CA3AF"           # good / bad / no change
# Neutral entries (text / muted / grid / bg) are the SAME in both palettes and readable on white and on black:
# the browser can prefer dark while the app shows light, so chart text must never depend on that guess.
NEUTRAL = dict(bg="rgba(0,0,0,0)", text="#6B7280", muted="#8A919C", grid="rgba(128,128,128,0.22)")
LIGHT = dict(bg="#FFFFFF", text="#111827", muted="#6B7280", grid="#E5E7EB", band="#F3F4F6", accent=ACCENT,
             series=["#1F5FBF", "#D97706", "#7C3AED", "#0891B2", "#A16207"], other="#C3C9D3",
             compare="#9CA3AF", up=UP, down=DOWN, zero=ZERO,
             seq=[[0, "#F3F6FB"], [0.5, "#8FB0E3"], [1, "#1F5FBF"]],
             fill="rgba(31,95,191,0.10)")
DARK = dict(bg="#0E1117", text="#F3F4F6", muted="#9CA3AF", grid="#2A2F3A", band="#1A1F29", accent="#4C8DF0",
            series=["#4C8DF0", "#C97A08", "#9575F0", "#1A9DB3", "#B98734"], other="#4B5563",
            compare="#6B7280", up="#22C55E", down="#F87171", zero="#6B7280",
            seq=[[0, "#151A23"], [0.5, "#2E5FA8"], [1, "#6FA3F5"]],
            fill="rgba(76,141,240,0.14)")
LIGHT.update(NEUTRAL)
DARK.update(NEUTRAL)
LIGHT["band"] = DARK["band"] = "rgba(128,128,128,0.12)"
MAX_SERIES = 5
NA = "n/a"            # a percentage of a zero base, or a KPI that cannot be computed under the current filters


def is_dark() -> bool:
    try:
        return (st.context.theme.type or "light") == "dark"
    except Exception:
        return False


def palette() -> dict:
    return DARK if is_dark() else LIGHT


def series_colors(names: list) -> dict:
    """Fixed order by entity (the caller sorts by importance); 'Other' always grey."""
    pal = palette()
    out, i = {}, 0
    for n in names:
        if str(n) == "Other":
            out[n] = pal["other"]
        else:
            out[n] = pal["series"][min(i, len(pal["series"]) - 1)]
            i += 1
    return out


def delta_color(v) -> str:
    pal = palette()
    try:
        x = float(v)
    except (TypeError, ValueError):
        return pal["zero"]
    return pal["up"] if x > 0 else (pal["down"] if x < 0 else pal["zero"])


# ---------------------------------------------------------------- numbers
def currency_symbol(code: str) -> str:
    return {"USD": "$", "EUR": "€", "GBP": "£"}.get(code, code + " ")


def _short(a: float) -> tuple[float, str, int]:
    """(scaled value, suffix, decimals): 2.3M · 750k · 39.8k · 1,234."""
    if a >= 1_000_000:
        return a / 1_000_000, "M", 1
    if a >= 100_000:
        return a / 1_000, "k", 0
    if a >= 10_000:
        return a / 1_000, "k", 1
    return a, "", -1


def fmt_value(v, kind: str = "float", currency: str = "USD", short: bool = True) -> str:
    """Format one number. kind: currency | percent | int | float | text.  $750k · 250k · 4.2% · $17.14."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if isinstance(v, float) and math.isnan(x):
        return "–"
    if kind == "percent":
        return f"{x * 100:.1f}%"
    sign = "-" if x < 0 else ""
    a, suffix, dec = _short(abs(x)) if short else (abs(x), "", -1)
    if kind == "currency":
        digits = dec if suffix else (0 if a >= 1000 else 2)
        return f"{sign}{currency_symbol(currency)}{a:,.{digits}f}{suffix}"
    if kind == "int":
        return f"{sign}{a:,.{dec}f}{suffix}" if suffix else f"{sign}{a:,.0f}"
    if suffix:
        return f"{sign}{a:,.{dec}f}{suffix}"
    return f"{sign}{a:,.1f}" if a >= 100 else f"{sign}{a:,.2f}"


def axis_format(kind: str, currency: str = "USD") -> dict:
    if kind == "percent":
        return dict(tickformat=".0%")
    if kind == "currency":
        sym = currency_symbol(currency)
        return dict(tickprefix=sym if len(sym) == 1 else "", tickformat="~s")
    return dict(tickformat="~s")


def hover_format(kind: str, currency: str = "USD") -> str:
    if kind == "percent":
        return "%{y:.1%}"
    if kind == "currency":
        sym = currency_symbol(currency)
        return f"{sym}%{{y:,.2f}}" if len(sym) == 1 else f"%{{y:,.2f}} {currency}"
    if kind == "int":
        return "%{y:,.0f}"
    return "%{y:,.2f}"


GRID = "rgba(128,128,128,0.22)"          # readable on light AND dark backgrounds


def style(fig, height: int = 340, legend: bool = True):
    """Apply the dashboard look to any Plotly figure.
    Text, hover and background colours are NOT set here: Streamlit's chart theme picks them for the theme that is
    really on screen (the browser may prefer dark while the app shows light, so guessing would give white-on-white).
    """
    pal = palette()
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=36, b=8),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Manrope, sans-serif", size=12),
        title=dict(font=dict(family="Urbanist, sans-serif", size=15), x=0, xanchor="left"),
        legend=dict(orientation="h", yanchor="top", y=-0.2, xanchor="left", x=0, title_text="") if legend else None,
        showlegend=legend, hovermode="closest", bargap=0.25, colorway=pal["series"],
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, zeroline=False)
    fig.update_yaxes(showgrid=True, gridcolor=GRID, gridwidth=1, zeroline=False, linecolor=GRID)
    return fig


# Labels: normal case, grey, POSITIVE margins only (a negative margin made the old "FILTERS" label overlap
# the Reset button). tests/test_v11.py checks there is no negative margin here.
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Manrope:wght@400;600&family=Urbanist:wght@600;700&display=swap');
.stApp, .stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea, .stApp button p,
[data-testid="stMarkdownContainer"] { font-family: 'Manrope', sans-serif; }
[data-testid="stIconMaterial"], .material-symbols-rounded { font-family: 'Material Symbols Rounded' !important; }
h1, h2, h3, [data-testid="stMetricValue"] { font-family: 'Urbanist', sans-serif !important; font-weight: 700; }
.section-label { color: #6B7280; font-size: 0.85rem; font-weight: 600; margin: 1.1rem 0 0.15rem 0; }
.bar-label { color: #6B7280; font-size: 0.8rem; font-weight: 600; margin: 0.2rem 0 0.35rem 0; }
.page-answers { color: #6B7280; font-size: 1rem; margin: 0 0 0.3rem 0; }
.context-line { color: #6B7280; font-size: 0.82rem; margin: 0.25rem 0 0.6rem 0; }
.source { color: #6B7280; font-size: 0.78rem; margin: 0.15rem 0 0.4rem 0; }
.insight { font-size: 1rem; margin: 0.4rem 0 0.8rem 0; }
.badge { display: inline-block; font-size: 0.72rem; font-weight: 600; padding: 0.1rem 0.5rem; margin-left: 0.3rem;
         border-radius: 4px; border: 1px solid #C3C9D3; color: #374151; }
.badge-demo { border-style: dashed; }
.badge-live { background: #1F5FBF; border-color: #1F5FBF; color: #FFFFFF; }
.rank-row { display: grid; grid-template-columns: minmax(90px, 38%) 1fr auto; gap: 0.6rem; align-items: center;
            font-size: 0.85rem; margin: 0.18rem 0; }
.rank-track { height: 6px; background: rgba(156,163,175,0.25); border-radius: 3px; overflow: hidden; }
.rank-fill { height: 6px; border-radius: 3px; }
.rank-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rank-value { font-variant-numeric: tabular-nums; text-align: right; }
.target-track { height: 5px; background: rgba(156,163,175,0.25); border-radius: 3px; overflow: hidden; margin: 0.1rem 0 0 0; }
.target-fill { height: 5px; border-radius: 3px; }
.target-line { color: #6B7280; font-size: 0.75rem; margin: 0.1rem 0 0.4rem 0; }
[data-testid="stPopoverBody"] { min-width: 400px; }
[data-testid="stAppDeployButton"] { display: none !important; }   /* hide only Deploy; the menu keeps Settings */
/* "Press Enter to apply" and the "12/60" counter sat on top of the typed text in narrow inputs: hidden everywhere.
   Text still applies on Enter or when leaving the box; editors use st.form with one Save button. */
[data-testid="InputInstructions"] { display: none !important; }
.classification { color: #6B7280; font-size: 0.72rem; border-top: 1px solid rgba(156,163,175,0.35);
                  padding-top: 0.4rem; margin-top: 1.5rem; }
</style>
"""


def fmt_span(a, b) -> str:
    """A short date span: '11 Jan 2027' · '5–11 Jan 2027' · '28 Jun – 4 Jul 2026' ·
    '28 Dec 2026 – 3 Jan 2027'."""
    if a == b:
        return f"{a.day} {a:%b %Y}"
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}–{b.day} {b:%b %Y}"
    if a.year == b.year:
        return f"{a.day} {a:%b} – {b.day} {b:%b %Y}"
    return f"{a.day} {a:%b %Y} – {b.day} {b:%b %Y}"


_MD_SPECIAL = "\\`*_{}[]()#+-.!|~<>$"


def md_escape(text: str) -> str:
    """User text inside st.markdown / st.caption: shown as typed (no markdown, no HTML)."""
    return "".join("\\" + ch if ch in _MD_SPECIAL else ch for ch in str(text))


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def section(label: str, title: str):
    """Section header: small grey label (normal case) + title. No coloured bar."""
    st.markdown(f'<div class="section-label">{html.escape(label)}</div>', unsafe_allow_html=True)
    st.subheader(title)


def source_line(text: str):
    st.markdown(f'<div class="source">{html.escape(text)}</div>', unsafe_allow_html=True)
