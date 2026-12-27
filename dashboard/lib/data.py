"""Local data layer: DuckDB over the Parquet files (instant), DEMO / LIVE mode, schema discovery.

No AWS here. LIVE = dashboard/data/<client>/ filled by sync.py; DEMO = dashboard/data/_demo/ from demo_data.py.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

from lib.config import Settings
from lib.schema import DATASETS
from lib.sql import IDENT_RE, SQLSafetyError

MONTHLY_KPI_DATE = "make_date(CAST(year AS INTEGER), CAST(month AS INTEGER), 1)"


@dataclass
class Source:
    mode: str                     # "live" | "demo"
    data_dir: Path
    manifest: dict = field(default_factory=dict)

    @property
    def version(self) -> str:
        return f"{self.mode}|{self.data_dir}|{self.manifest.get('refreshed_at', '')}"

    def has(self, name: str) -> bool:
        info = self.manifest.get("datasets", {}).get(name, {})
        return (self.data_dir / f"{name}.parquet").exists() and int(info.get("rows", 1) or 0) > 0


def _manifest(d: Path) -> dict:
    try:
        return json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def live_available(settings: Settings) -> bool:
    m = _manifest(settings.data_dir)
    return any(v.get("status") == "ok" for v in m.get("datasets", {}).values())


def pick_source(settings: Settings, prefer_demo: bool = False) -> Source:
    """LIVE when synced data exists (and demo is not forced), else DEMO (generated on first use)."""
    if not prefer_demo and os.environ.get("DASHBOARD_DEMO", "") != "1" and live_available(settings):
        return Source("live", settings.data_dir, _manifest(settings.data_dir))
    from demo_data import ensure_demo
    d = ensure_demo()
    return Source("demo", d, _manifest(d))


def columns(name: str) -> dict[str, str]:
    """Contract columns + the derived `date` column some KPI views get in DuckDB."""
    cols = dict(DATASETS[name]["columns"])
    if "date" not in cols and DATASETS[name].get("date_col") == "date":
        cols["date"] = "date"
    return cols


def _view_sql(name: str, path: Path) -> str:
    if not IDENT_RE.match(name) or name not in DATASETS:
        raise SQLSafetyError(f"bad dataset name {name!r}")
    p = str(path).replace("\\", "/").replace("'", "''")
    cols = DATASETS[name]["columns"]
    extra = ""
    if DATASETS[name].get("date_col") == "date" and "date" not in cols:
        extra = ", CAST(full_date AS DATE) AS date" if "full_date" in cols else f", {MONTHLY_KPI_DATE} AS date"
    return f"CREATE OR REPLACE VIEW \"{name}\" AS SELECT *{extra} FROM read_parquet('{p}')"


@st.cache_resource(show_spinner=False, max_entries=4)
def _connection(data_dir: str, version: str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(database=":memory:")
    con.execute("SET threads TO 4")
    for name in DATASETS:
        f = Path(data_dir) / f"{name}.parquet"
        if f.exists():
            con.execute(_view_sql(name, f))
        else:   # an empty view with the right columns: pages show "no data" instead of crashing
            cols = ", ".join(f'CAST(NULL AS {_duck_type(t)}) AS "{c}"' for c, t in columns(name).items())
            con.execute(f'CREATE OR REPLACE VIEW "{name}" AS SELECT {cols} WHERE FALSE')
    return con


def _duck_type(t: str) -> str:
    return {"date": "DATE", "ts": "TIMESTAMP", "int": "BIGINT", "float": "DOUBLE"}.get(t, "VARCHAR")


def connection(src: Source) -> duckdb.DuckDBPyConnection:
    return _connection(str(src.data_dir), src.version)


@st.cache_data(show_spinner=False, max_entries=2000, ttl=3600)
def _query(sql: str, params: tuple, data_dir: str, version: str) -> pd.DataFrame:
    cur = _connection(data_dir, version).cursor()
    try:
        return cur.execute(sql, list(params)).df()
    finally:
        cur.close()


def query(src: Source, sql: str, params: list | tuple = ()) -> pd.DataFrame:
    """Run a DuckDB query (values always as parameters). Cached by SQL + parameters + data version."""
    return _query(sql, tuple(params), str(src.data_dir), src.version)


@st.cache_data(show_spinner=False)
def _discover(data_dir: str, version: str, hide: tuple, max_values: int, ranges: tuple) -> dict:
    """Categorical dimensions (with their values) and numeric range columns found in the fact datasets."""
    con = _connection(data_dir, version)
    dims: dict[str, set] = {}
    rng: dict[str, list] = {}
    for name, spec in DATASETS.items():
        if spec["kind"] != "fact" or not (Path(data_dir) / f"{name}.parquet").exists():
            continue
        for c, t in spec["columns"].items():
            if c in hide:
                continue
            if t == "str":
                vals = con.execute(f'SELECT DISTINCT CAST("{c}" AS VARCHAR) FROM "{name}" WHERE "{c}" IS NOT NULL '
                                   f'LIMIT {int(max_values) + 1}').fetchall()
                dims.setdefault(c, set()).update(v[0] for v in vals)
            elif c in ranges and t in ("int", "float"):
                lo, hi = con.execute(f'SELECT MIN("{c}"), MAX("{c}") FROM "{name}"').fetchone()
                if lo is not None:
                    cur = rng.get(c, [lo, hi])
                    rng[c] = [min(cur[0], lo), max(cur[1], hi)]
    dims = {k: sorted(v) for k, v in dims.items() if 1 < len(v) <= max_values}
    return {"dims": dims, "ranges": rng}


def discover(src: Source, settings: Settings) -> dict:
    f = settings.filters
    return _discover(str(src.data_dir), src.version, tuple(f.get("hide") or ()), int(f.get("max_values") or 300),
                     tuple(f.get("ranges") or ()))


MAIN_FACTS = ("payments_daily", "subscription_events_daily", "active_base_daily", "usage_daily")


@st.cache_data(show_spinner=False)
def _date_bounds(data_dir: str, version: str) -> tuple:
    """(first day, last day, first COMMON day, last COMMON day) over the main datasets.
    The common range is where every dataset has data; periods outside it are partial."""
    con = _connection(data_dir, version)
    lo = hi = clo = chi = None
    for name in MAIN_FACTS:
        if (Path(data_dir) / f"{name}.parquet").exists():
            a, b = con.execute(f'SELECT MIN(CAST(date AS DATE)), MAX(CAST(date AS DATE)) FROM "{name}"').fetchone()
            if a is not None:
                lo, hi = (a if lo is None else min(lo, a)), (b if hi is None else max(hi, b))
                clo, chi = (a if clo is None else max(clo, a)), (b if chi is None else min(chi, b))
    return lo, hi, clo, chi


def date_bounds(src: Source):
    """(first day, last day) with any data."""
    return _date_bounds(str(src.data_dir), src.version)[:2]


def common_bounds(src: Source):
    """(first day, last day) where every main dataset has data."""
    return _date_bounds(str(src.data_dir), src.version)[2:]


def dq_freshness(src: Source) -> pd.Timestamp | None:
    """When the last DQ run happened (UTC; the app shows it in the viewer's time zone)."""
    if not src.has("dq_results"):
        return None
    df = query(src, 'SELECT MAX(executed_at) AS t FROM "dq_results"')
    t = df["t"].iloc[0] if len(df) else None
    return None if t is None or pd.isna(t) else pd.Timestamp(t)
