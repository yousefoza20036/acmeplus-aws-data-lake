"""v1.3.5: times in the viewer's browser time zone, UTC when it is unknown."""
import datetime as dt

from lib import localtime as lt

T = "2026-12-03T13:36:00+00:00"          # winter: Cairo UTC+2, New York UTC-5


def test_two_zones():
    assert lt.fmt(T, lt.zone_from("Africa/Cairo", -120)) == "15:36 (your time, Africa/Cairo)"
    assert lt.fmt(T, lt.zone_from("America/New_York", 300)) == "08:36 (your time, America/New_York)"


def test_summer_time_follows_the_zone():
    assert lt.fmt("2026-07-01T13:36:00Z", lt.zone_from("America/New_York", None)) == "09:36 (your time, America/New_York)"


def test_fallbacks():
    assert lt.fmt(T, lt.zone_from(None, None)) == "13:36 (UTC)"
    assert lt.fmt(T, lt.zone_from("Mars/Olympus", -120)) == "15:36 (your time, UTC+02:00)"   # unknown name: offset
    assert lt.fmt(T, lt.zone_from(None, 330)) == "08:06 (your time, UTC-05:30)"
    assert lt.fmt(T, lt.zone_from(None, "junk")) == "13:36 (UTC)"
    assert lt.fmt(T) == "13:36 (UTC)"                                          # outside a browser session
    assert lt.fmt(None) == "–" and lt.fmt("not a time") == "–"


def test_inputs_and_dates():
    cairo = lt.zone_from("Africa/Cairo", None)
    assert lt.fmt("2026-12-03 13:36:00", cairo) == "15:36 (your time, Africa/Cairo)"     # no zone = UTC
    assert lt.fmt(dt.datetime(2026, 12, 3, 13, 36), cairo, label=False) == "15:36"
    year = dt.datetime.now().year
    assert lt.fmt(f"{year}-11-30T14:47:42Z", cairo, date=True) == "30 Nov 16:47 (your time, Africa/Cairo)"
    assert lt.fmt("2020-01-05T23:30:00Z", cairo, date=True, label=False) == "6 Jan 2020 01:30"
    import pandas as pd
    assert lt.fmt(pd.Timestamp("2026-12-03 13:36"), cairo, label=False) == "15:36"


def test_footer_label():
    assert lt.label(lt.zone_from("Africa/Cairo", None)) == "your time zone (Africa/Cairo)"
    assert lt.label(lt.zone_from(None, None)) == "UTC"
