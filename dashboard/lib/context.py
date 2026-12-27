"""The page context: settings + data source + filter state, with small helpers the pages use."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import pandas as pd
import streamlit as st

from lib import data
from lib.config import Settings
from lib.filters import compare_range
from lib.schema import DATASETS
from lib.sql import build_where, time_bucket


@dataclass
class Ctx:
    settings: Settings
    src: data.Source
    state: dict
    disc: dict
    page_cols: set = field(default_factory=set)       # columns of the datasets this page uses
    common: tuple = (None, None)                      # days where every main dataset has data

    # ---- dates
    @property
    def range(self) -> tuple[dt.date, dt.date]:
        return self.state["date_from"], self.state["date_to"]

    @property
    def cmp_range(self):
        return compare_range(*self.range, self.state["compare"])

    @property
    def gran(self) -> str:
        return self.state["granularity"]

    def bucket(self, col: str = "date", gran: str | None = None) -> str:
        """SQL for the time bucket of a (whitelisted) date column at the chosen granularity."""
        if col not in ("date", "cohort_month", "full_date", "executed_at"):
            raise ValueError(col)
        return time_bucket(f'"{col}"', gran or self.gran)

    # ---- data
    def has(self, name: str) -> bool:
        return self.src.has(name)

    def cols(self, name: str) -> dict[str, str]:
        return data.columns(name)

    def where(self, name: str, date_range=None, skip=(), no_date: bool = False) -> tuple[str, list, list]:
        spec = DATASETS[name]
        return build_where(self.state, self.cols(name), date_col=None if no_date else spec.get("date_col"),
                           grain=spec.get("grain"), dq_flags=self.settings.dq_flags, date_range=date_range,
                           skip=skip)

    def q(self, sql: str, params=()) -> pd.DataFrame:
        return data.query(self.src, sql, params)

    def agg(self, name: str, select: str, group: str = "", date_range=None, skip=(), order: str = "",
            no_date: bool = False, extra_where: str = "") -> pd.DataFrame:
        """SELECT <select> FROM <name> WHERE <filters> [AND extra] [GROUP BY] [ORDER BY].
        `select`, `group`, `order`, `extra_where` are fixed strings written in the page code (never user input)."""
        w, p, _na = self.where(name, date_range=date_range, skip=skip, no_date=no_date)
        if extra_where:
            w = (w + " AND " if w else " WHERE ") + extra_where
        sql = f'SELECT {select} FROM "{name}"{w}'
        if group:
            sql += f" GROUP BY {group}"
        if order:
            sql += f" ORDER BY {order}"
        return self.q(sql, p)

    def not_applicable(self, name: str) -> list[str]:
        return self.where(name)[2]

    def na_icon(self, name: str) -> None:
        """Small info icon on a chart whose data cannot use some active filters (tooltip says which)."""
        na = self.not_applicable(name)
        if na:
            labels = ", ".join(self.settings.label(c) for c in na)
            st.caption(":material/info: Some filters don't apply here",
                       help=f"This chart's data has no {labels}, so those filters are kept but don't change it.")

    note_na = na_icon                                   # old name, same behaviour

    # ---- labels / formats
    def label(self, col: str) -> str:
        return self.settings.label(col)

    def fmt(self, col: str, dtype: str | None = None) -> str:
        return self.settings.fmt(col, dtype)

    @property
    def cur(self) -> str:
        return self.settings.currency


def current() -> Ctx:
    """The context built by page.start() for this run."""
    ctx = st.session_state.get("_ctx")
    if ctx is None:
        st.error("Open the dashboard with:  py -m streamlit run dashboard/app.py")
        st.stop()
    return ctx
