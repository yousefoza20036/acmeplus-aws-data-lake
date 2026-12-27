"""14 · Targets: named targets with their own dates, shown on the Overview cards (dashboard/state/targets.json)."""
import datetime as dt

import streamlit as st

from lib import kpi_units, page, targets, theme

ctx = page.start("Targets", "flag", "Set named targets with their own dates and see whether each one is reached.",
                 ["payments_daily", "subscription_events_daily", "active_base_daily", "usage_daily",
                  "usage_active_periods"])
ss = st.session_state
CARD = targets.CARD

items = targets.load()
by_id = {t["id"]: t for t in items}
editing = by_id.get(ss.get("target:edit"))
if ss.get("target:edit") and editing is None:          # deleted meanwhile
    ss.pop("target:edit", None)
p = f"target:{editing['id']}:" if editing else "target:new:"   # keys per target: each edit starts from its values


def _clear_form(prefix: str) -> None:
    for k in [k for k in ss if str(k).startswith(prefix)]:
        del ss[k]


def _save(tid: str | None, prefix: str) -> None:
    k = ss.get("target:kpi")
    err = targets.save_target({"id": tid, "name": ss.get(f"{prefix}name"), "kpi": k,
                               "value": kpi_units.to_stored(k, ss.get(f"{prefix}{k}:value")),
                               "from": _iso(ss.get(f"{prefix}from")), "to": _iso(ss.get(f"{prefix}to")),
                               "direction": ss.get(f"{prefix}{k}:direction")})
    if err:
        ss["target:err"] = err
        return
    ss["target:msg"] = f"Target “{ss.get(f'{prefix}name', '').strip()}” {'saved' if tid else 'added'}."
    _clear_form(prefix)
    ss.pop("target:edit", None)


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, dt.date) else None


def _edit(tid: str) -> None:
    _clear_form(f"target:{tid}:")
    ss["target:edit"] = tid
    ss["target:kpi"] = by_id[tid]["kpi"]


def _cancel() -> None:
    ss.pop("target:edit", None)


def _delete(tid: str) -> None:
    name = by_id[tid]["name"] if tid in by_id else "Target"
    targets.delete(tid)
    if ss.get("target:edit") == tid:
        ss.pop("target:edit", None)
    ss["target:msg"] = f"Target “{name}” deleted."


# ---------------------------------------------------------------- editor
with st.container(border=True, key="target:editor"):
    st.markdown(f"**Edit target: {theme.md_escape(editing['name'])}**" if editing else "**Add a target**")
    if "target:kpi" not in ss:
        ss["target:kpi"] = list(CARD)[0]
    k = st.selectbox("KPI", list(CARD), format_func=lambda x: CARD[x][0], key="target:kpi",
                     help="Pick the KPI first: the unit and the default direction follow it.")
    st.caption(f":material/info: {targets.method_text(k)}")
    same = editing is not None and editing["kpi"] == k             # the stored value only fits its own KPI
    d0, d1 = ((dt.date.fromisoformat(editing["from"]), dt.date.fromisoformat(editing["to"])) if editing
              else targets.current_month())
    unit = kpi_units.unit_label(k, ctx.cur)
    with st.form(key=f"{p}form", border=False, enter_to_submit=False):
        c1, c2, c3 = st.columns([2.2, 1.4, 1.6], vertical_alignment="bottom")
        c1.text_input("Name", value=editing["name"] if editing else "", key=f"{p}name", max_chars=targets.NAME_MAX,
                      placeholder="e.g. Revenue December")
        c2.number_input(f"Target ({unit})", min_value=0.0, key=f"{p}{k}:value",
                        value=kpi_units.to_typed(k, editing["value"]) if same else None,
                        placeholder=kpi_units.example(k), step=kpi_units.input_step(k),
                        format=kpi_units.input_format(k))
        c3.radio("Direction", list(targets.DIRECTIONS), format_func=targets.DIRECTIONS.get, key=f"{p}{k}:direction",
                 index=list(targets.DIRECTIONS).index(editing["direction"] if same else targets.default_direction(k)),
                 horizontal=True)
        c4, c5, _ = st.columns([1.2, 1.2, 2.2], vertical_alignment="bottom")
        c4.date_input("From", value=d0, key=f"{p}from", format="DD/MM/YYYY")
        c5.date_input("To", value=d1, key=f"{p}to", format="DD/MM/YYYY")
        b1, b2, _ = st.columns([1, 1, 4])
        b1.form_submit_button("Save" if editing else "Add target", key=f"{p}save", type="primary",
                              icon=":material/flag:",
                              on_click=_save, args=(editing["id"] if editing else None, p))
        if editing:
            b2.form_submit_button("Cancel", key=f"{p}cancel", on_click=_cancel)
    st.caption("Each target uses its own From – To dates: the date range of the filter bar does not change it. "
               "The other filters (Customer, Payment, …) still apply.")
if ss.get("target:err"):
    st.error(ss.pop("target:err"), icon=":material/error:")
if ss.get("target:msg"):
    st.success(ss.pop("target:msg"), icon=":material/check:")

# ---------------------------------------------------------------- table
if not items:
    st.info("No targets yet. Add one above: it then shows as a progress bar on the Overview KPI card.",
            icon=":material/flag:")
else:
    latest = targets.latest_data_day(ctx)
    st.markdown(f"**{len(items)} target{'s' if len(items) != 1 else ''}**"
                + (f" · data up to {latest.day} {latest:%b %Y}" if latest else ""))
    widths = [1.8, 1.4, 1.6, 1, 1, 1.3, 1.6, 0.55, 0.55]
    head = st.columns(widths, vertical_alignment="center")
    for col, h in zip(head, ["Name", "KPI", "Range", "Target", "Actual", "Progress", "Status", "", ""]):
        col.markdown(f"<span class='section-label'>{h}</span>", unsafe_allow_html=True)
    for t, res in targets.evaluate_all(ctx, items):
        fmt = CARD[t["kpi"]][1]
        row = st.container(border=True, key=f"target:{t['id']}:row")
        c = row.columns(widths, vertical_alignment="center")
        c[0].markdown(theme.md_escape(t["name"]))
        c[1].markdown(theme.md_escape(CARD[t["kpi"]][0]))
        c[2].markdown(theme.md_escape(targets.fmt_range(t)))
        c[3].markdown(theme.md_escape(theme.fmt_value(t["value"], fmt, ctx.cur)))
        c[4].markdown(theme.md_escape(theme.fmt_value(res["actual"], fmt, ctx.cur)))
        c[5].markdown(theme.md_escape(res["progress"]))
        c[6].markdown(theme.md_escape(targets.status_text(res)))
        c[7].button("", key=f"target:{t['id']}:edit", on_click=_edit, args=(t["id"],), icon=":material/edit:",
                    help="Edit")
        c[8].button("", key=f"target:{t['id']}:delete", on_click=_delete, args=(t["id"],),
                    icon=":material/delete:", help="Delete")
    theme.source_line("Higher is better: % of target (above 999%: ×N). Lower is better: % under / over the target. "
                      "In progress = the To date is after the latest data. n/a = no value under the current filters.")
