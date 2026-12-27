# Dashboard v1.3 plan: My board, Segment A vs B, Chart notes, Targets, What-if, Watch rules

> **v1.3.1 update:** Chart notes (F3) were removed, and Targets were redesigned (named targets with their own dates, no "kind"). See the README "Tools" section for the current behaviour.

Branch `dashboard-v1-3-board-segments-notes-targets`. One pull request, one commit per feature (+1 docs/tests).
Nothing under `cdk/`, `config/` or `.github/workflows/deploy-dev.yml` changes. The blue `#1F5FBF` accent, the filter
bar, the page layouts and every existing URL stay as they are.

## 0. What exists today (the parts the features build on)

| Piece | What it does | Reused by |
|---|---|---|
| `lib/filters.py` | The ONE filter store `st.session_state["fs"]`; `resolve()` turns it into the `state` dict the SQL builder reads; URL is a copy (`p g c from to d.* x.* r.* dq an hp xf`) | F1 frozen pins, F2 segments (both get a **deep copy**) |
| `lib/context.py` `Ctx` | settings + source + `state` + helpers (`where`, `agg`, `q`, `bucket`) | F1/F2 build a second `Ctx` with `dataclasses.replace(ctx, state=copy)` → every existing query function works unchanged |
| `lib/kpis.py` | `CARDS` (12 headline KPIs: key, label, format, higher-is-good), `summary(ctx, range)`, `series(ctx)` per bucket, `trend()`, partial periods | F2 delta table, F4 targets, F5 what-if inputs, F6 rules |
| `lib/blocks.trend_panel` | The main trend chart with "Split by" | F1 pins, F2 A/B charts |
| `lib/charts.render` | Every chart goes through it: draws, "View data", CSV, target line, cross-filter | F1 pin button, F3 note markers |
| `lib/data.query` | DuckDB query cached by SQL + bound parameters + data version | G8: the parameters already encode the whole filter state |
| `lib/theme.py` | palette + `fmt_value` | G9 |

Baseline (before any change): see section 9.

## 1. Shared pieces (written first, used by every feature)

### 1.1 `lib/state_store.py` (G5)
- Files: `dashboard/state/{board,notes,targets,watch_rules}.json`; folder overridable with `DASHBOARD_STATE_DIR`
  (tests point it to a temp folder so they never touch real files). `dashboard/state/` added to `.gitignore`.
- Format: `{"schema_version": 1, "items": [...]}`.
- `load(name, validate_item)`: missing file → `[]`; unreadable JSON / wrong top level / newer schema_version →
  rename to `<name>.json.broken-<YYYYmmdd-HHMMSS>`, remember a warning, return `[]` (never raises). Each item goes
  through the feature's validator: bad items are dropped (counted in the warning), unknown keys ignored.
- `save(name, items)`: under a module-level `threading.Lock`: write `<name>.json.tmp-<pid>-<thread>` then
  `os.replace` (atomic on Windows and Linux). `update(name, fn)` = load + change + save inside the same lock, so two
  viewers on the network never lose each other's edit.
- `warnings()` → shown once per page run as `st.warning` ("notes.json was damaged; saved as … and started empty").
- IDs: `uuid4().hex[:12]`, never derived from user text.

### 1.2 Chart catalog `lib/catalog.py` (needed by F1 and F2)
A pin must re-draw a chart outside its page, so a pin stores a **chart id**, never SQL. The catalog maps each id to
its fixed definition (page, title, dataset, measure SQL written in code, format, snapshot / additive, split dims).
`trend_panel` calls get their definition from the catalog, so the page and the board draw the *same* chart.
The SQL never comes from a file: a pin with an unknown id is "unavailable".

Explorer pins store `{dataset, measure, agg, d1, d2, chart, top, sort}`; on replay every field is checked again
against the dataset schema by the existing `build_aggregate` whitelist → unknown column = "unavailable" card.

### 1.3 Namespaced keys (G2)
`charts.render(..., ns="")` and `blocks.trend_panel(..., ns="")`: every widget key gets the prefix
(`f"{ns}{key}"`), the data-column names do not. `ns=""` keeps today's keys exactly (old sessions / tests unchanged).
New prefixes: `board:<pin_id>:`, `seg:A:` / `seg:B:`, `note:<id>:`, `target:<kpi>:`, `rule:<id>:`, `whatif:`.

**Places where the same chart can be drawn twice in one run** (all get a namespace):
1. My board: the same chart pinned twice (two pins, two `pin_id`s) → `board:<pin_id>:`.
2. Segment A vs B: each catalog chart of the page drawn for A and B *and* once more by the page itself →
   `seg:A:` / `seg:B:` / page (no prefix). Pages: Overview (`revenue_ttv`, `active_subscriptions`), Revenue (`mrr`),
   Subscribers (`net_adds`), Payments (`success_rate`).
3. The pin button itself: `pin:<page>:<chart_id>` on the page, never drawn on the board.
4. Explorer: one chart per run today (`ex_<dataset>`); its pins on the board are under `board:<pin_id>:`.

### 1.4 Filter isolation (G3)
- Global filters stay in `fs`. A frozen pin stores `filters.state_to_params(fs)` (the same format as the URL and
  saved views, so it is validated by the existing `params_to_store` on load).
- Segments live in `st.session_state["seg"] = {"on", "A": {"name", "dims", "cross"}, "B": {...}}`, created as a
  `copy.deepcopy` of the global dims. Segment widgets use their own keys (`seg:A:dim:<col>`) and write only to
  `seg`. Nothing calls `F.write_url` or touches `fs` from a pin or a segment.
- Tests compare `fs` and the URL before / after every pin and segment action.

## 2. F1 My board

| | |
|---|---|
| New files | `lib/board.py` (pin store, validate, add / remove / move / rename, draw a pin), `views/12_my_board.py` |
| Changed | `lib/catalog.draw` (📌 popover after every catalog chart on its page), `lib/charts.render` + `lib/blocks.trend_panel` (key prefix), `views/11_explorer.py`, the 7 pages whose trend charts moved into the catalog, `app.py` (Tools section) |
| Pin format | `{"id", "chart": "<catalog id>" or "explorer", "spec": {...explorer only}, "title", "filters": "follow" or {URL params}, "split": "<dim or none>", "created": ISO}` |
| Pin button | popover "📌 Pin": title (default = chart title), radio "Follow global filters" (default) / "Freeze current filters", Pin. Shows "Pinned ✓ (open My board)" after. |
| Board page | grid of 2 columns; each card: editable title (text input, saved on change), ↑ ↓, Remove, "Open on its page" (`st.page_link` with the page's URL + the pin's filters when frozen), and a small line "Follows global filters" / "Frozen filters: …". Empty → "Nothing pinned yet: press 📌 on any chart." |
| Unavailable pin | chart id not in catalog, page gone, or Explorer column missing → small grey card "This chart is no longer available" + Remove. Never an exception. |

Edge cases: pin twice (two cards, distinct keys) · frozen filter value no longer exists (dropped by
`params_to_store`, line says "1 filter value no longer exists") · 10 pins (time it, G8) · reorder at the top/bottom
(button disabled) · title > 80 chars (cut) · empty data for frozen filters (normal empty state).

Tests: pin / unpin / reorder through the real buttons (AppTest); follow vs frozen (change global filter → follow
card changes, frozen does not); unavailable card for unknown id and missing column; same chart on board twice + on
its page → no `DuplicateWidgetID`; `fs` and URL unchanged after every board action.

## 3. F2 Segment A vs B

| | |
|---|---|
| New file | `lib/segments.py` (state, popovers, side-by-side block, delta table) |
| Changed | `views/01_overview.py`, `02_revenue.py`, `03_subscribers.py`, `06_payments.py`: one call `segments.block(ctx, page_id)` right under the KPI row |
| UI | toggle "Compare segments" (key `seg:on`). When on: two name inputs (default "A", "B", max 30 chars) and one popover per segment with the same grouped filters as the bar (keys `seg:A:dim:<col>`), a "Copy global filters" button for each. Then a delta table and the page's catalog charts side by side (A left, B right). |
| Dates | taken from the global filters (same range + granularity for A and B); only dimensions + cross-filters differ |
| Delta table | rows = the page's KPIs (Overview: all 12 cards; Revenue: Revenue, Net revenue, MRR, ARPU; Subscribers: Active, New, Churned, Net adds, Churn rate; Payments: the 6 cards of the page — transactions, success rate, failed, refunds, revenue at risk, processing fees) · columns A, B, A − B, % vs B. Percent KPIs: A − B in percentage points, "% vs B" = n/a. B = 0 → "n/a"; missing → the theme's dash (G6). |

Edge cases: A or B returns no rows → that side shows the empty state, the table shows "—"; both segments identical
→ all deltas 0; filters not applicable to a chart → the existing ⓘ note; a value removed from the data.

Tests: deltas on demo data equal `summary(A) − summary(B)` computed directly; empty segment (impossible value
combination) → message, no exception; A, B and page chart on one page → no duplicate keys; `fs` / URL unchanged
after editing a segment filter; old page without the toggle renders exactly as before.

## 4. F3 Chart notes

| | |
|---|---|
| New files | `lib/notes.py` (store, validate, bucket placement, figure markers), `views/13_notes.py` |
| Changed | `lib/charts.line` / `charts.bars` mark time-series figures (`meta["ts"] = True`); `charts.render(..., gran=None)` adds the markers; `trend_panel` and the pages pass `gran=ctx.gran` where the x axis is a time bucket |
| Note | `{"id", "date": "YYYY-MM-DD", "text": max 200 chars, "color": one of theme palette series names or "default", "created"}` |
| Marker | dotted vertical line at the bucket START that contains the date (week → Monday, month → 1st, quarter → 1st of quarter, day → the day) + an invisible marker at the top whose hover shows the escaped date + text. Only when that bucket is inside the chart's x range. Colour from `theme.palette()` |
| Notes page | add (date, text, colour) · table sorted by date (toggle newest / oldest first) · edit / delete per row |

Escaping: text goes through `html.escape` before it reaches Plotly hover (Plotly renders a subset of HTML) and is
shown with `st.text` / dataframe (never `unsafe_allow_html`) on the page. Over 200 chars → refused with a message.

Tests: in-range shown / out-of-range hidden; bucket placement for day / week / month / quarter (e.g. 2026-07-15 →
2026-07-13 week, 2026-07-01 month); `<script>` / `**bold**` / `<b>` stored as typed and shown escaped; delete;
201 chars refused; non-time chart (heatmap, waterfall) never gets markers.

## 5. F4 Targets

| | |
|---|---|
| New files | `lib/targets.py` (store, validate, evaluate), `views/14_targets.py` |
| Changed | `views/01_overview.py` KPI cards: under each card with a target, a thin progress bar + "82% of target" in green / red |
| Target | `{"kpi": one of kpis.CARDS keys, "value": float > 0, "kind": "sum_per_month" or "level", "direction": "higher" or "lower" (default from CARDS)}`; one target per KPI |
| Evaluate | sum: `expected = value × days_in_range / 30.44`, actual = `summary()` for the range. level: actual = the latest COMPLETE period of `series()` (fallback: `summary()` end of range), expected = value. `ratio = actual / expected`; good = `ratio ≥ 1` (higher) or `≤ 1` (lower) |
| Page | table of the 12 KPIs: value, kind, direction, current actual, % of target; set / clear per KPI |

Sensible default kinds shown on the page: revenue, net revenue, new, churned, net adds → sum per month; MRR,
active, churn rate, ARPU, success rate, DAU, DAU/MAU → level.

Edge cases: expected 0 or actual missing → "n/a", no bar (G6); negative actual (net adds) → bar at 0, % shown;
range shorter than a day impossible (preset minimum 1 day).

Tests: pro-rating (31-day range, 3 000 per month → 3 000 × 31 ÷ 30.44 ≈ 3 055.2); level uses the latest complete period; direction
(churn 4% vs target 5%, lower is better → green); KPI missing under filters → "n/a"; card shows the bar in the app.

## 6. F5 What-if (Revenue page)

| | |
|---|---|
| New file | `lib/whatif.py` (pure functions: inputs from the last complete month, `project()`), section in `views/02_revenue.py` as a new tab "What-if" (existing tabs unchanged) |
| Sliders | price −30…+30 % · churn −5…+5 pp per month · new subscribers −50…+50 % · horizon 1–12 months; keys `whatif:*`; defaults 0 / 0 / 0 / 6 |
| Inputs | from the **last complete month** (monthly `series()` on a copy of the state with granularity = month): subs₀ = active at month end, churn = churned ÷ (start base + new), new = billable acquisitions, ARPU = MRR ÷ active |
| Formula (code + info box) | `churn' = clamp(churn + Δchurn, 0, 1)`; `subs[t+1] = subs[t] × (1 − churn') + new × (1 + Δnew)`; `MRR[t] = subs[t] × ARPU × (1 + Δprice)`. Baseline = the same function with all Δ = 0, so zero sliders give exactly the baseline. |
| Output | baseline vs scenario lines (MRR and subscribers; scenario dotted) + table per month, titled "Scenario — not real data". Never writes a file, never touches `fs`. |

Edge cases: no complete month in range → "Needs one complete month of data: widen the date range"; active 0 →
ARPU n/a → message; churn clamped at 0 % and 100 %.

Tests: zero sliders = baseline (equal floats); higher price → higher MRR every month; higher churn → fewer subs;
churn clamp (churn 3 % − 5 pp → 0 %; 98 % + 5 pp → 100 %); page renders with sliders moved; `fs` unchanged.

## 7. F6 Watch rules

| | |
|---|---|
| New files | `lib/watch.py` (store, validate, evaluate), `views/15_watch_rules.py` |
| Changed | `views/01_overview.py`: a 🔔 badge line under each KPI card with a triggered rule + an expander "Watch: 2 triggered" above the cards (hidden when there are no rules) |
| Rule | `{"id", "name" ≤ 60 chars, "kpi": CARDS key, "op": "<" "<=" ">" ">=", "threshold": float, "on": "latest" or "range", "enabled": bool}` |
| Evaluate | value = `summary(range)[kpi]` or latest complete period of `series()`; operator from a fixed dict (`operator.lt` …, never `eval`); `None` / NaN → status "n/a", not triggered; disabled → "off" |
| Page | add / edit / enable / delete; table with the current value and status (triggered / ok / n/a / off) |

Tests: each operator on both sides of the threshold (and equal); latest vs range give different values on demo data;
disabled rule never triggers; KPI unavailable (filter that empties payments) → n/a; badge + "Watch: N triggered" in
the app.

## 8. Navigation, help, docs

- `app.py`: new sidebar section **"Tools"**: My board, Notes, Targets, Watch rules (URL paths `my-board`, `notes`,
  `targets`, `watch-rules`). Existing sections and URLs unchanged. Each new page has a one-line `answers` text.
- README "Web dashboard": a short subsection per feature (what, where, where its data is stored).
- G1 test: patch `boto3.Session`, `pyathena.connect` and `sync.run_sync` to raise → every page (old + new, with
  segments on, pins, notes, targets, rules) still renders.
- G4 test: old links (`/revenue?p=90d&g=week&c=none`, `d.country=EG|SA&x.country=1`, `xf=…`, `r.hour_utc=6~18`)
  → same store as before v1.3 (compared with `params_to_store`), no new parameter required.
- G8: time Overview with A vs B on and the board with 10 pins in AppTest (demo); goal < 3 s per run after the first
  (cold) one. The DuckDB cache already keys on SQL + parameters (the whole filter state); if needed, `summary()` /
  `series()` get an extra `st.cache_data` keyed on a hash of the state.
- `tests/test_pages.py::test_eleven_pages_exist` becomes 15 pages (the only old test that changes; it counts pages).

## 9. Baseline

Recorded on 2026-12-01 before any change, on `main` at `fc9c133`:
- `pytest dashboard/tests`: **169 passed in 61 s** (every page rendered headless in demo mode, with and without URL
  filters, and on uneven "live" data at all 4 granularities).
- `streamlit run dashboard/app.py --server.headless true` (demo): health endpoint `ok` in under 1 s, no errors in the log.

## 10. Decisions (approved 2026-12-01)

1. **"Pulse" page** = **Overview** (the page with all headline KPI cards): the watch list and the target bars are there.
2. **Pins**: 📌 on the **21 trend charts** of the catalog (Overview 2, Revenue 2, Subscribers 5, Engagement 5,
   Payments 4, Promotions & value 2, App versions 1) **and every Explorer chart**. One-off visuals (Sankey, waterfall,
   calendars, cohort heatmap, treemap, ranked lists, the Revenue "Breakdown" with its own pickers) get no pin in
   v1.3; they can be rebuilt in the Explorer and pinned from there.
3. **Segments are not in the URL** (G3): a shared link opens without segments (README says so).
4. **One server process**: the lock protects many viewers of ONE `streamlit run`. Two separate processes on the same
   folder are not locked against each other (atomic writes still prevent half-written files; the last save wins).

## 11. Measured (demo data, this PC)

- Overview with Segment A vs B on: 0.24–0.29 s per rerun. My board with 10 pins (5 follow, 5 frozen): first run
  0.44 s, reruns 0.25–0.32 s, after a global filter change 0.27 s. The existing DuckDB query cache (SQL + bound
  parameters, which hold the whole filter state) was enough; no extra cache layer was added.
