"""Plotly chart builders + the common wrapper (view data, download, target line, cross-filter on click).

Partial periods: a frame with a bool column `partial` is drawn with those buckets dotted / lighter
(lines: dotted segment; bars: faded), and render() adds a one-line note. See lib/kpis.mark_partial.
"""
from __future__ import annotations

import html
import io
import math

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from lib import theme
from lib.filters import add_cross_filter

ANOMALY_Z = 2.5
PARTIAL_NOTE = ("Dotted / lighter = a partial period (the data starts or ends inside it). "
                "To leave them out: Chart options → Hide partial periods.")


# ---------------------------------------------------------------- helpers
def fold_other(df: pd.DataFrame, dim: str, measure: str, n: int = 4) -> tuple[pd.DataFrame, list]:
    """Keep the n biggest values of `dim` (by total of `measure`), the rest becomes 'Other'. Returns (df, order)."""
    if df.empty:
        return df, []
    tot = df.groupby(dim, dropna=False)[measure].sum().abs().sort_values(ascending=False)
    keep = list(tot.index[:n])
    out = df.copy()
    out[dim] = out[dim].where(out[dim].isin(keep), "Other").astype(str)
    order = [str(k) for k in keep] + (["Other"] if (out[dim] == "Other").any() else [])
    group = [c for c in out.columns if c not in (measure,) and out[c].dtype.kind not in "fi"]
    out = out.groupby(group, as_index=False, dropna=False)[measure].sum()
    return out, order


def anomaly_mask(y: pd.Series, window: int = 14, z: float = ANOMALY_Z) -> pd.Series:
    """Rolling z-score against the PREVIOUS `window` points (the point itself is not in its own baseline)."""
    y = pd.to_numeric(y, errors="coerce").astype(float)
    w = max(4, min(window, len(y) // 3 or 4))
    base = y.shift(1).rolling(w, min_periods=max(3, w // 2))
    sd = base.std()
    score = (y - base.mean()) / sd.replace(0, np.nan)
    return score.abs() > z


def empty(msg: str = "No data for these filters. Try a longer date range (Date range → All), remove a filter "
                     "(the ✕ chips above) or press Reset all.") -> None:
    st.info(msg, icon=":material/filter_alt_off:")


def _num(s) -> pd.Series:
    return pd.to_numeric(pd.Series(s), errors="coerce").astype("float64")


def _partial_split(part: pd.DataFrame, y: str):
    """(solid y, dotted y): dotted holds the partial points + their neighbours so the segment connects."""
    vals = _num(part[y]).values
    if "partial" not in part or not part["partial"].astype(bool).any():
        return vals, None
    p = part["partial"].astype(bool).values
    keep = p | np.roll(p, 1) & (np.arange(len(p)) > 0) | np.roll(p, -1) & (np.arange(len(p)) < len(p) - 1)
    return np.where(p, np.nan, vals), np.where(keep, vals, np.nan)


# ---------------------------------------------------------------- builders
def line(df: pd.DataFrame, x: str, y: str, color: str | None = None, *, kind: str = "float", currency: str = "USD",
         title: str = "", compare: pd.DataFrame | None = None, anomalies: bool = False, area: bool = False,
         stacked: bool = False, order: list | None = None, target: float | None = None, height: int = 320,
         fill: bool = True, extremes: bool = True):
    """Lines. One series: soft area fill, last value labelled, max / min marked. Comparison = dotted grey."""
    fig = go.Figure()
    pal = theme.palette()
    hover = theme.hover_format(kind, currency)
    groups = [(None, df)] if not color else [(g, df[df[color] == g]) for g in (order or list(df[color].unique()))]
    colors = theme.series_colors([g for g, _ in groups]) if color else {None: pal["accent"]}
    has_partial = False
    for g, part in groups:
        part = part.sort_values(x).reset_index(drop=True)
        solid, dotted = _partial_split(part, y)
        has_partial = has_partial or dotted is not None
        name = str(g) if g is not None else (title or y)
        if area and stacked:
            kw = dict(stackgroup="one")
            solid = _num(part[y]).values                    # stacked areas: draw all, fade partial via note
        elif area or (fill and not color):
            kw = dict(fill="tozeroy", fillcolor=pal["fill"] if not color else None)
        else:
            kw = {}
        fig.add_trace(go.Scatter(x=part[x], y=solid, name=name, mode="lines", line=dict(color=colors[g], width=2),
                                 connectgaps=False, legendgroup=name,
                                 hovertemplate=f"%{{x|%d %b %Y}}<br>{hover}<extra>{g if g is not None else ''}</extra>",
                                 customdata=[[g]] * len(part) if g is not None else None, **kw))
        if dotted is not None and not (area and stacked):
            fig.add_trace(go.Scatter(x=part[x], y=dotted, name=f"{name} (partial)", mode="lines+markers",
                                     line=dict(color=colors[g], width=2, dash="dot"), opacity=0.55,
                                     marker=dict(size=5), legendgroup=name, showlegend=False,
                                     hovertemplate=f"%{{x|%d %b %Y}} (partial period)<br>{hover}<extra></extra>"))
        if not color and extremes and len(part) >= 3:
            vals = _num(part[y])
            full = vals.where(~part["partial"].astype(bool)) if "partial" in part else vals
            last_i = vals.last_valid_index()
            if full.notna().sum() >= 3:
                for idx, tag in ((full.idxmax(), "max"), (full.idxmin(), "min")):
                    if idx == last_i:           # the last value is labelled already
                        continue
                    fig.add_trace(go.Scatter(x=[part[x].iloc[idx]], y=[vals.iloc[idx]], mode="markers+text",
                                             marker=dict(size=8, color=pal["bg"], line=dict(color=colors[g], width=2)),
                                             text=[f"{tag} {theme.fmt_value(vals.iloc[idx], kind, currency)}"],
                                             textposition="top center", textfont=dict(color=pal["muted"], size=10),
                                             showlegend=False, hoverinfo="skip"))
            last = vals.last_valid_index()
            if last is not None:
                fig.add_annotation(x=part[x].iloc[last], y=vals.iloc[last], xanchor="left", xshift=6, showarrow=False,
                                   text=f"<b>{theme.fmt_value(vals.iloc[last], kind, currency)}</b>",
                                   font=dict(color=colors[g], size=11))
    if compare is not None and not compare.empty and not color:
        c = compare.sort_values(x)
        fig.add_trace(go.Scatter(x=c[x], y=_num(c[y]).values, name="Comparison period", mode="lines",
                                 line=dict(color=pal["compare"], width=2, dash="dot"),
                                 hovertemplate=f"%{{x|%d %b %Y}} (shifted)<br>{hover}<extra>comparison</extra>"))
    if anomalies and not color and len(df) >= 8:
        d = df.sort_values(x).reset_index(drop=True)
        m = anomaly_mask(d[y])
        if m.any():
            fig.add_trace(go.Scatter(x=d.loc[m, x], y=_num(d.loc[m, y]).values, mode="markers", name="Anomaly",
                                     marker=dict(size=13, symbol="diamond-open", color=pal["text"],
                                                 line=dict(color=pal["text"], width=2)),
                                     hovertemplate=f"Anomaly %{{x|%d %b %Y}}<br>{hover}<extra></extra>"))
    if target:
        fig.add_hline(y=target, line_dash="dash", line_color=pal["muted"], annotation_text="Target",
                      annotation_font_color=pal["muted"])
    fig.update_yaxes(**theme.axis_format(kind, currency))
    fig.update_layout(title_text=title, hovermode="x unified" if color else "closest",
                      meta={"partial": has_partial}, margin=dict(r=60))
    return theme.style(fig, height=height, legend=bool(color) or compare is not None)


def bars(df: pd.DataFrame, x: str, y: str, color: str | None = None, *, kind: str = "float", currency: str = "USD",
         title: str = "", horizontal: bool = False, stacked: bool = True, order: list | None = None,
         select_dim: str | None = None, height: int = 320, percent: bool = False, labels: bool = False):
    fig = go.Figure()
    pal = theme.palette()
    groups = [(None, df)] if not color else [(g, df[df[color] == g]) for g in (order or list(df[color].unique()))]
    colors = theme.series_colors([g for g, _ in groups]) if color else {None: pal["accent"]}
    hover = theme.hover_format(kind, currency).replace("%{y", "%{x") if horizontal else theme.hover_format(kind, currency)
    has_partial = False
    for g, part in groups:
        cd = part[[select_dim]].astype(str).values if select_dim and select_dim in part else None
        opac = None
        if "partial" in part and part["partial"].astype(bool).any():
            has_partial = True
            opac = np.where(part["partial"].astype(bool).values, 0.4, 1.0)
        vals = _num(part[y]).values
        fig.add_trace(go.Bar(x=vals if horizontal else part[x], y=part[x] if horizontal else vals,
                             orientation="h" if horizontal else "v", name=str(g) if g is not None else y,
                             marker=dict(color=colors[g], opacity=opac, line=dict(color=pal["bg"], width=1)),
                             text=[theme.fmt_value(v, kind, currency) for v in vals] if labels else None,
                             textposition="outside" if labels else None, cliponaxis=False,
                             customdata=cd, hovertemplate=f"%{{{'y' if horizontal else 'x'}}}<br>{hover}"
                                                          f"<extra>{g if g is not None else ''}</extra>"))
    fig.update_layout(title_text=title, barmode=("relative" if stacked else "group"),
                      barnorm="percent" if percent else None,
                      meta={"partial": has_partial})
    ax = theme.axis_format("float" if percent else kind, currency)
    (fig.update_xaxes if horizontal else fig.update_yaxes)(**ax)
    if horizontal:
        fig.update_yaxes(autorange="reversed", showgrid=False)
        fig.update_xaxes(showgrid=True, gridcolor=pal["grid"])
    return theme.style(fig, height=height, legend=bool(color))


def waterfall(steps: list[tuple[str, float, str]], *, currency: str = "USD", title: str = "", height: int = 340):
    """steps: (label, value, 'absolute'|'relative'|'total'). Totals in the accent colour, deductions grey."""
    pal = theme.palette()
    running, labels = 0.0, []
    for _label, v, m in steps:                      # a 'total' bar shows the running total, not its input
        running = float(v) if m == "absolute" else running + (float(v) if m == "relative" else 0.0)
        labels.append(theme.fmt_value(running if m == "total" else v, "currency", currency))
    fig = go.Figure(go.Waterfall(
        x=[s[0] for s in steps], y=[s[1] for s in steps], measure=[s[2] for s in steps],
        text=labels, textposition="outside", cliponaxis=False,
        connector=dict(line=dict(color=pal["grid"], width=1)),
        increasing=dict(marker=dict(color=pal["accent"])), decreasing=dict(marker=dict(color=pal["zero"])),
        totals=dict(marker=dict(color=pal["accent"]))))
    fig.update_layout(title_text=title)
    fig.update_yaxes(**theme.axis_format("currency", currency))
    return theme.style(fig, height=height, legend=False)


def movers_chart(mv: pd.DataFrame, *, kind: str, currency: str = "USD", title: str = "", height: int = 340):
    """'What changed': one bar per mover, green up / red down / grey zero, value labels, biggest change on top."""
    pal = theme.palette()
    d = mv.sort_values("change", ascending=False).reset_index(drop=True)
    labels = d["dimension"].astype(str) + ": " + d["value"].astype(str)
    text = []
    for ch, pct in zip(d["change"], d["change_pct"]):
        t = ("+" if ch > 0 else "") + theme.fmt_value(ch, kind, currency)
        if pd.notna(pct):
            t += f" ({pct:+.0%})"
        text.append(t)
    # the value sits next to its name on the axis ("Country: EG · +$1,614 (+27%)"): it can never collide with a bar
    names = [f"{lab} · {t}" for lab, t in zip(labels, text)]
    fig = go.Figure(go.Bar(x=_num(d["change"]).values, y=names, orientation="h", text=text,
                           textposition="none",
                           marker=dict(color=[theme.delta_color(c) for c in d["change"]]),
                           hovertemplate="%{y}<extra></extra>"))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showgrid=True, gridcolor=pal["grid"], zeroline=True, zerolinecolor=pal["muted"],
                     **theme.axis_format(kind, currency))
    fig.update_layout(title_text=title, margin=dict(r=20))
    return theme.style(fig, height=height, legend=False)


def heatmap(df: pd.DataFrame, x: str, y: str, z: str, *, kind: str = "float", currency: str = "USD", title: str = "",
            x_order: list | None = None, y_order: list | None = None, height: int = 360, text: bool = True,
            scale: list | None = None):
    pal = theme.palette()
    if df.empty:
        return theme.style(go.Figure(), height=height)
    piv = df.pivot_table(index=y, columns=x, values=z, aggfunc="sum")
    if x_order:
        piv = piv.reindex(columns=[c for c in x_order if c in piv.columns])
    if y_order:
        piv = piv.reindex([r for r in y_order if r in piv.index])
    piv = piv.apply(pd.to_numeric, errors="coerce").astype("float64")      # pd.NA -> NaN (an empty cell)
    labels = [[theme.fmt_value(v, kind, currency) if pd.notna(v) else "" for v in row] for row in piv.values]
    fig = go.Figure(go.Heatmap(z=piv.values, x=[str(c) for c in piv.columns], y=[str(r) for r in piv.index],
                               colorscale=scale or pal["seq"], text=labels,
                               texttemplate="%{text}" if text else None, hoverongaps=False,
                               hovertemplate="%{y} · %{x}<br>%{text}<extra></extra>",
                               xgap=2, ygap=2, colorbar=dict(thickness=10, outlinewidth=0,
                                                             tickformat=".0%" if kind == "percent" else "~s")))
    fig.update_layout(title_text=title)
    fig.update_yaxes(showgrid=False, autorange="reversed", type="category")
    fig.update_xaxes(type="category")
    return theme.style(fig, height=height, legend=False)


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def calendar(df: pd.DataFrame, date: str, value: str, *, kind: str = "float", currency: str = "USD",
             title: str = "", height: int = 300):
    """Calendar heatmap: one cell per day, weekdays down, weeks across."""
    if df.empty:
        return theme.style(go.Figure(), height=height)
    d = df.copy()
    d[date] = pd.to_datetime(d[date])
    d["week"] = (d[date] - pd.to_timedelta(d[date].dt.day_of_week, unit="D")).dt.strftime("%d %b %y")
    d["weekday"] = d[date].dt.day_name()
    weeks = list(dict.fromkeys(d.sort_values(date)["week"]))
    return heatmap(d, "week", "weekday", value, kind=kind, currency=currency, title=title, x_order=weeks,
                   y_order=WEEKDAYS, height=height, text=False)


def treemap(df: pd.DataFrame, path: list[str], value: str, *, kind: str = "currency", currency: str = "USD",
            title: str = "", height: int = 380):
    pal = theme.palette()
    if df.empty:
        return theme.style(go.Figure(), height=height)
    d = df.copy()
    d["_v"] = _num(d[value]).clip(lower=0)
    labels, parents, values, ids = [], [], [], []
    for a, part in d.groupby(path[0]):
        ids.append(str(a)); labels.append(str(a)); parents.append(""); values.append(float(part["_v"].sum()))
        if len(path) > 1:
            for b, sub in part.groupby(path[1]):
                ids.append(f"{a}/{b}"); labels.append(str(b)); parents.append(str(a)); values.append(float(sub["_v"].sum()))
    total = sum(v for v, p in zip(values, parents) if p == "") or 1
    fig = go.Figure(go.Treemap(ids=ids, labels=labels, parents=parents, values=values, branchvalues="total",
                               text=[f"{theme.fmt_value(v, kind, currency)} · {v / total:.0%}" for v in values],
                               texttemplate="<b>%{label}</b><br>%{text}", hovertemplate="%{label}<br>%{text}<extra></extra>",
                               marker=dict(colorscale=pal["seq"], colors=values, line=dict(color=pal["bg"], width=2))))
    fig.update_layout(title_text=title)
    return theme.style(fig, height=height, legend=False)


def small_multiples(df: pd.DataFrame, x: str, y: str, by: str, order: list, *, kind: str = "float",
                    currency: str = "USD", title: str = "", cols: int = 3):
    """One mini line per value of `by` (same y scale, so they compare)."""
    order = [o for o in order if o in set(df[by])][:9]
    n = max(1, len(order))
    rows = math.ceil(n / cols)
    pal = theme.palette()
    fig = make_subplots(rows=rows, cols=cols, subplot_titles=[str(o) for o in order], shared_yaxes=True,
                        vertical_spacing=0.14, horizontal_spacing=0.05)
    for i, val in enumerate(order):
        part = df[df[by] == val].sort_values(x).reset_index(drop=True)
        solid, dotted = _partial_split(part, y)
        r, c = i // cols + 1, i % cols + 1
        fig.add_trace(go.Scatter(x=part[x], y=solid, mode="lines", line=dict(color=pal["accent"], width=2),
                                 fill="tozeroy", fillcolor=pal["fill"], showlegend=False, name=str(val)), row=r, col=c)
        if dotted is not None:
            fig.add_trace(go.Scatter(x=part[x], y=dotted, mode="lines", line=dict(color=pal["accent"], dash="dot"),
                                     opacity=0.55, showlegend=False), row=r, col=c)
    fig.update_yaxes(**theme.axis_format(kind, currency))
    fig.update_annotations(font=dict(size=11, color=pal["muted"]))
    fig.update_layout(title_text=title)
    return theme.style(fig, height=170 * rows + 60, legend=False)


def sankey(df: pd.DataFrame, src: str, tgt: str, value: str, *, title: str = "", height: int = 380):
    pal = theme.palette()
    if df.empty:
        return theme.style(go.Figure(), height=height)
    left = [f"{v} " for v in df[src]]           # trailing space: "from" and "to" nodes stay separate
    nodes = sorted(set(left)) + sorted(set(df[tgt].astype(str)))
    idx = {n: i for i, n in enumerate(nodes)}
    up = "rgba(21,128,61,0.35)" if not theme.is_dark() else "rgba(34,197,94,0.35)"
    down = "rgba(185,28,28,0.30)" if not theme.is_dark() else "rgba(248,113,113,0.30)"
    fig = go.Figure(go.Sankey(
        node=dict(label=nodes, pad=14, thickness=14, color=[pal["accent"]] * len(nodes),
                  line=dict(color=pal["bg"], width=1)),
        link=dict(source=[idx[s] for s in left], target=[idx[str(t)] for t in df[tgt]],
                  value=pd.to_numeric(df[value], errors="coerce").fillna(0).astype("float64"),
                  color=[up if str(e) == "upgrade" else down for e in df.get("event_type", [""] * len(df))])))
    fig.update_layout(title_text=title)
    return theme.style(fig, height=height, legend=False)


def ranked_list(df: pd.DataFrame, label: str, value: str, *, kind: str = "int", currency: str = "USD",
                title: str = "", top: int = 8) -> None:
    """Ranked mini-bar list: label · thin bar · value (grey when 0). HTML-escaped."""
    pal = theme.palette()
    d = df.copy()
    d[value] = _num(d[value]).fillna(0)
    d = d.sort_values(value, ascending=False).head(top)
    if title:
        st.markdown(f"**{html.escape(title)}**")
    if d.empty:
        empty()
        return
    mx = float(d[value].abs().max()) or 1.0
    rows = []
    for lab, v in zip(d[label], d[value]):
        w = 0 if v == 0 else max(2.0, abs(v) / mx * 100)
        col = pal["zero"] if v == 0 else pal["accent"]
        rows.append(f'<div class="rank-row"><span class="rank-label" title="{html.escape(str(lab))}">'
                    f'{html.escape(str(lab))}</span><div class="rank-track"><div class="rank-fill" '
                    f'style="width:{w:.1f}%;background:{col}"></div></div><span class="rank-value">'
                    f'{html.escape(theme.fmt_value(v, kind, currency))}</span></div>')
    st.markdown("".join(rows), unsafe_allow_html=True)


def generic(df: pd.DataFrame, chart: str, x: str, y: str, color: str | None, *, kind: str, currency: str,
            title: str = "", height: int = 380):
    """Explorer charts: line / bar / stacked / area / heatmap / scatter / box / treemap."""
    pal = theme.palette()
    if chart in ("line", "area"):
        return line(df, x, y, color, kind=kind, currency=currency, title=title, area=chart == "area",
                    stacked=chart == "area" and bool(color), height=height)
    if chart in ("bar", "stacked"):
        return bars(df, x, y, color, kind=kind, currency=currency, title=title, stacked=chart == "stacked",
                    select_dim=x, height=height)
    if chart == "heatmap" and color:
        return heatmap(df, x, color, y, kind=kind, currency=currency, title=title, height=height)
    if chart == "scatter":
        fig = go.Figure(go.Scatter(x=df[x], y=_num(df[y]).values, mode="markers",
                                   marker=dict(size=9, color=pal["accent"], line=dict(color=pal["bg"], width=2)),
                                   text=df[color] if color else None))
        fig.update_yaxes(**theme.axis_format(kind, currency))
        return theme.style(fig.update_layout(title_text=title), height=height, legend=False)
    if chart == "box":
        fig = go.Figure()
        for g, part in ([(None, df)] if not color else list(df.groupby(color))):
            fig.add_trace(go.Box(x=part[x] if color is None else [str(g)] * len(part), y=_num(part[y]).values,
                                 name=str(g or y), marker_color=pal["accent"], line=dict(width=1.5)))
        fig.update_yaxes(**theme.axis_format(kind, currency))
        return theme.style(fig.update_layout(title_text=title), height=height, legend=False)
    if chart == "treemap":
        return treemap(df, [c for c in (x, color) if c], y, kind=kind, currency=currency, title=title, height=height)
    return bars(df, x, y, color, kind=kind, currency=currency, title=title, height=height)


# ---------------------------------------------------------------- the wrapper every page uses
def clicked_value(fig, ev, select_from: str = "customdata"):
    """The dimension value of the first clicked point, or None.
    Uses the point's customdata, else looks it up in the figure's own trace (curve + point index)."""
    try:
        pts = list(ev["selection"]["points"]) if ev is not None else []
    except (KeyError, TypeError):
        pts = []
    if not pts:
        return None
    p = dict(pts[0])
    if select_from != "customdata":
        return p.get(select_from)
    cd = p.get("customdata")
    if cd is None:
        try:
            trace = fig.data[int(p.get("curve_number", 0))]
            idx = p.get("point_index", p.get("point_number"))
            cd = None if trace.customdata is None else trace.customdata[int(idx)]
        except (IndexError, TypeError, ValueError):
            cd = None
    if isinstance(cd, (list, tuple, np.ndarray)):
        cd = cd[0] if len(cd) else None
    return None if cd is None else str(cd)


def render(fig, df: pd.DataFrame, key: str, *, select_dim: str | None = None, select_from: str = "customdata",
           disc: dict | None = None, target: bool = False, caption: str | None = None, ns: str = "") -> None:
    """Draw a chart + 'View data' (table + CSV download). select_dim: clicking a mark cross-filters on it.
    ns: widget-key prefix (e.g. "board:<pin>:", "seg:A:") so one chart can be drawn twice in a run. A chart drawn
    with a prefix (board, segments) never cross-filters: it must not change the global filters."""
    if df is None or df.empty:
        empty()
        return
    v = st.session_state.get("xf_v", 0)
    k = f"{ns}{key}"
    meta = getattr(fig.layout, "meta", None) or {}
    if target:
        t = st.session_state.get(f"target_{k}")
        if t:
            fig.add_hline(y=t, line_dash="dash", line_color=theme.palette()["muted"], annotation_text="Target",
                          annotation_font_color=theme.palette()["muted"])
    if select_dim and disc is not None and not ns:
        fig.update_layout(clickmode="event+select")
        ev = st.plotly_chart(fig, key=f"ch_{k}_{v}", on_select="rerun", selection_mode=("points",),
                             config={"displaylogo": False})
        val = clicked_value(fig, ev, select_from)
        if val is not None and add_cross_filter(select_dim, val, disc):
            st.rerun()
    else:
        st.plotly_chart(fig, key=f"ch_{k}", config={"displaylogo": False})
    if isinstance(meta, dict) and meta.get("partial"):
        theme.source_line(PARTIAL_NOTE)
    if caption:
        theme.source_line(caption)
    with st.expander("View data", expanded=False, icon=":material/table:"):
        st.dataframe(df, hide_index=True, height=min(400, 38 + 35 * len(df)))
        c1, c2 = st.columns([1, 1])
        c1.download_button("Download CSV", df.to_csv(index=False).encode("utf-8"), file_name=f"{key}.csv",
                           mime="text/csv", key=f"dl_{k}", on_click="ignore")
        if target:
            c2.number_input("Target line (0 = none)", key=f"target_{k}", value=None, placeholder="none")


def to_excel(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        df.to_excel(xw, index=False, sheet_name="data")
    return buf.getvalue()
