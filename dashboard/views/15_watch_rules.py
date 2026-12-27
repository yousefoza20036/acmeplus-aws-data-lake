"""15 · Watch rules: a KPI + operator + threshold, checked on the filtered data (dashboard/state/watch_rules.json)."""
import streamlit as st

from lib import kpi_units, kpis, page, theme, watch

ctx = page.start("Watch rules", "notifications", "Get a 🔔 on the Overview when a KPI crosses a threshold.",
                 ["payments_daily", "subscription_events_daily", "active_base_daily", "usage_daily",
                  "usage_active_periods"])
ss = st.session_state
CARD = watch.CARD

rules = watch.load()
by_id = {r["id"]: r for r in rules}
editing = by_id.get(ss.get("rule:edit"))
if ss.get("rule:edit") and editing is None:            # deleted meanwhile
    ss.pop("rule:edit", None)
p = f"rule:{editing['id']}:" if editing else "rule:new:"


def _clear_form(prefix: str) -> None:
    for k in [k for k in ss if str(k).startswith(prefix)]:
        del ss[k]


def _save(rid: str | None, prefix: str) -> None:
    k = ss.get("rule:kpi")
    err = watch.save_rule({"id": rid, "name": ss.get(f"{prefix}name"), "kpi": k, "op": ss.get(f"{prefix}{k}:op"),
                           "threshold": kpi_units.to_stored(k, ss.get(f"{prefix}{k}:threshold")),
                           "on": ss.get(f"{prefix}on"), "enabled": ss.get(f"{prefix}enabled", True)})
    if err:
        ss["rule:err"] = err
        return
    ss["rule:msg"] = "Rule saved." if rid else "Rule added."
    _clear_form(prefix)
    ss.pop("rule:edit", None)


def _edit(rid: str) -> None:
    _clear_form(f"rule:{rid}:")
    ss["rule:edit"] = rid
    ss["rule:kpi"] = by_id[rid]["kpi"]


def _cancel() -> None:
    ss.pop("rule:edit", None)


def _delete(rid: str) -> None:
    watch.delete(rid)
    if ss.get("rule:edit") == rid:
        ss.pop("rule:edit", None)
    ss["rule:msg"] = "Rule deleted."


# ---------------------------------------------------------------- editor
with st.container(border=True, key="rule:editor"):
    st.markdown(f"**Edit rule: {theme.md_escape(editing['name'])}**" if editing else "**Add a rule**")
    if "rule:kpi" not in ss:
        ss["rule:kpi"] = list(CARD)[0]
    kpi = st.selectbox("KPI", list(CARD), format_func=lambda k: CARD[k][0], key="rule:kpi",
                       help="Pick the KPI first: the operator, the unit and the example follow it.")
    same = editing is not None and editing["kpi"] == kpi       # a stored threshold only fits its own KPI
    unit = kpi_units.unit_label(kpi, ctx.cur)
    with st.form(key=f"{p}form", border=False, enter_to_submit=False):
        c1, c2, c3, c4 = st.columns([2, 0.9, 1.4, 1.9], vertical_alignment="bottom")
        c1.text_input("Name", value=editing["name"] if editing else "", key=f"{p}name", max_chars=watch.NAME_MAX,
                      placeholder="e.g. Churn too high")
        c2.selectbox("Operator", list(watch.OPS), key=f"{p}{kpi}:op",
                     index=list(watch.OPS).index(editing["op"] if same else watch.default_op(kpi)))
        c3.number_input(f"Threshold ({unit})", key=f"{p}{kpi}:threshold",
                        value=kpi_units.to_typed(kpi, editing["threshold"]) if same else None,
                        placeholder=kpi_units.example(kpi), step=kpi_units.input_step(kpi),
                        format=kpi_units.input_format(kpi))
        c4.radio("Evaluated on", list(watch.ON), format_func=lambda o: watch.on_label(o, ctx.gran), key=f"{p}on",
                 index=list(watch.ON).index(editing["on"]) if editing else 0,
                 help=f"Latest {ctx.gran} = the last complete {ctx.gran} (follows the granularity of the filter bar). "
                      "Whole selected range = the KPI over the date range of the filter bar.")
        b1, b2, b3, _ = st.columns([1.1, 1, 1, 3], vertical_alignment="center")
        b1.toggle("Enabled", value=editing["enabled"] if editing else True, key=f"{p}enabled")
        b2.form_submit_button("Save" if editing else "Add rule", key=f"{p}save", type="primary", icon=":material/save:",
                              on_click=_save, args=(editing["id"] if editing else None, p))
        if editing:
            b3.form_submit_button("Cancel", key=f"{p}cancel", on_click=_cancel)
    st.caption(f":material/info: {watch.OP_HELP}" + (" Percent: type 5 for 5%." if kpi_units.is_percent(kpi) else ""))
if ss.get("rule:err"):
    st.error(ss.pop("rule:err"), icon=":material/error:")
if ss.get("rule:msg"):
    st.success(ss.pop("rule:msg"), icon=":material/check:")

# ---------------------------------------------------------------- list
if not rules:
    st.info("No watch rules yet. Add one above, e.g. Churn rate > 5 (%) on the latest week.",
            icon=":material/notifications:")
else:
    results = watch.evaluate_all(ctx, kpis.summary(ctx, ctx.range), kpis.series(ctx), rules)
    n = sum(1 for _r, res in results if res["status"] == watch.TRIGGERED)
    st.markdown(f"**Watch: {n} triggered** (with the current filters)")
    widths = [1.6, 1.8, 2.2, 1, 0.9, 0.55, 0.55]
    head = st.columns(widths, vertical_alignment="center")
    for col, h in zip(head, ["Rule", "Condition", "Evaluated period", "Value", "Status", "", ""]):
        col.markdown(f"<span class='section-label'>{h}</span>", unsafe_allow_html=True)
    for r, res in results:
        row = st.container(border=True, key=f"rule:{r['id']}:row")
        c = row.columns(widths, vertical_alignment="center")
        c[0].markdown(theme.md_escape(r["name"]))
        c[1].markdown(theme.md_escape(watch.condition(r, ctx.cur)))
        c[2].markdown(theme.md_escape(res["period"]))
        c[3].markdown(theme.md_escape(theme.fmt_value(res["value"], CARD[r["kpi"]][1], ctx.cur)))
        c[4].markdown(("🔔 " if res["status"] == watch.TRIGGERED else "") + res["status"])
        c[5].button("", key=f"rule:{r['id']}:edit", on_click=_edit, args=(r["id"],), icon=":material/edit:",
                    help="Edit")
        c[6].button("", key=f"rule:{r['id']}:delete", on_click=_delete, args=(r["id"],), icon=":material/delete:",
                    help="Delete")
    theme.source_line("n/a = the KPI has no value under the current filters (never triggers). off = disabled.")
