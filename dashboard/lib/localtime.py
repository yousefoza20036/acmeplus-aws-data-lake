"""Times in the VIEWER's time zone (their browser), e.g. "15:36 (your time, Africa/Cairo)".

The browser sends its zone name (st.context.timezone) and its offset (st.context.timezone_offset, in minutes, the
JavaScript way: UTC+2 = -120). Unknown name -> the offset ("your time, UTC+02:00"); nothing at all -> UTC ("(UTC)").
Stored times (manifest.json, logs, data) stay in UTC; only what is SHOWN is converted.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = dt.timezone.utc


@dataclass(frozen=True)
class Zone:
    tz: dt.tzinfo
    label: str                   # "your time, Africa/Cairo" | "your time, UTC+02:00" | "UTC"


def zone_from(name: str | None, offset_minutes: int | None) -> Zone:
    if name:
        try:
            return Zone(ZoneInfo(str(name)), f"your time, {name}")
        except (ZoneInfoNotFoundError, ValueError):
            pass
    if offset_minutes is not None:
        try:
            delta = -dt.timedelta(minutes=int(offset_minutes))
        except (TypeError, ValueError):
            delta = None
        if delta is not None and abs(delta) < dt.timedelta(hours=15):
            sign = "+" if delta >= dt.timedelta(0) else "-"
            h, m = divmod(int(abs(delta).total_seconds()) // 60, 60)
            return Zone(dt.timezone(delta), f"your time, UTC{sign}{h:02d}:{m:02d}")
    return Zone(UTC, "UTC")


def viewer_zone() -> Zone:
    """The current viewer's zone (UTC outside a browser session, e.g. in tests)."""
    try:
        import streamlit as st
        return zone_from(st.context.timezone, st.context.timezone_offset)
    except Exception:
        return Zone(UTC, "UTC")


def parse(t) -> dt.datetime | None:
    """ISO text, datetime or pandas Timestamp -> aware datetime (no zone = UTC). None/invalid -> None."""
    if t is None:
        return None
    if hasattr(t, "to_pydatetime"):
        try:
            t = t.to_pydatetime()
        except (ValueError, TypeError):
            return None
    if isinstance(t, str):
        try:
            t = dt.datetime.fromisoformat(t.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(t, dt.datetime):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def fmt(t, zone: Zone | None = None, date: bool = False, label: bool = True) -> str:
    """"15:36 (your time, Africa/Cairo)"; date=True: "3 Dec 15:36 (…)" (with the year when it isn't this year)."""
    d = parse(t)
    if d is None:
        return "–"
    zone = zone or viewer_zone()
    local = d.astimezone(zone.tz)
    text = f"{local:%H:%M}"
    if date:
        now = dt.datetime.now(zone.tz)
        text = f"{local.day} {local:%b}" + (f" {local.year}" if local.year != now.year else "") + f" {text}"
    return f"{text} ({zone.label})" if label else text


def label(zone: Zone | None = None) -> str:
    """For the footer: "your time zone (Africa/Cairo)" / "UTC"."""
    z = zone or viewer_zone()
    return "UTC" if z.label == "UTC" else f"your time zone ({z.label.removeprefix('your time, ')})"
