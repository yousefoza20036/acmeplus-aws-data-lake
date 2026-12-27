"""Filter / SQL builder: include, exclude, multi, ranges, DQ toggles, cross-filters, and SQL injection rejected."""
import datetime as dt

import duckdb
import pandas as pd
import pytest

from lib.sql import SQLSafetyError, build_aggregate, build_where, check_athena_select, quote_ident

COLS = {"date": "date", "country": "str", "method": "str", "hour_utc": "int", "ttv": "float",
        "is_dq_flagged": "int", "is_test_user": "int", "plan_inferred": "int"}
FLAGS = {"flagged": "is_dq_flagged", "unknown_plan": "is_unknown_plan", "inferred_plan": "plan_inferred",
         "test": "is_test_user"}


@pytest.fixture()
def con():
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-01-01", "2026-01-15", "2026-02-01", "2026-02-10", "2026-03-01", "2026-03-02"]),
        "country": ["EG", "SA", "EG", None, "AE", "EG"],
        "method": ["card", "wallet", "card", "card", "carrier_billing", "wallet"],
        "hour_utc": [1, 5, 9, 13, 18, 23],
        "ttv": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0],
        "is_dq_flagged": [0, 0, 1, 0, 0, 0],
        "is_test_user": [0, 0, 0, 0, 1, 0],
        "plan_inferred": [0, 1, 0, 0, 0, 0],
    })
    c = duckdb.connect()
    c.register("src", df)
    c.execute("CREATE TABLE t AS SELECT * FROM src")
    return c


def state(**kw):
    base = {"date_from": None, "date_to": None, "dims": {}, "ranges": {}, "dq": {"test": True}, "cross": []}
    base.update(kw)
    return base


def run(con, st, **kw):
    w, p, na = build_where(st, COLS, dq_flags=FLAGS, **kw)
    return con.execute(f"SELECT COALESCE(SUM(ttv), 0) FROM t{w}", p).fetchone()[0], w, p, na


# ---------------------------------------------------------------- behaviour
def test_no_filters_returns_everything(con):
    total, w, p, _ = run(con, state())
    assert total == 210 and w == "" and p == []


def test_include_single_and_multi(con):
    assert run(con, state(dims={"country": {"values": ["EG"], "mode": "include"}}))[0] == 100
    assert run(con, state(dims={"country": {"values": ["EG", "SA"], "mode": "include"}}))[0] == 120


def test_exclude_keeps_nulls(con):
    total, w, _, _ = run(con, state(dims={"country": {"values": ["EG"], "mode": "exclude"}}))
    assert total == 20 + 40 + 50          # SA, NULL country, AE
    assert "NOT IN" in w and "IS NULL" in w


def test_two_dimensions_combine_with_and(con):
    st = state(dims={"country": {"values": ["EG"], "mode": "include"}, "method": {"values": ["card"], "mode": "include"}})
    assert run(con, st)[0] == 40


def test_numeric_range(con):
    assert run(con, state(ranges={"hour_utc": (5, 13)}))[0] == 20 + 30 + 40
    assert run(con, state(ranges={"hour_utc": (13, 5)}))[0] == 90     # reversed bounds are fine


def test_date_range_and_month_grain(con):
    st = state(date_from=dt.date(2026, 1, 10), date_to=dt.date(2026, 2, 5))
    assert run(con, st, date_col="date")[0] == 20 + 30
    assert run(con, st, date_col="date", grain="month")[0] == 10 + 20 + 30   # month grain: from 1 Jan


def test_dq_toggles(con):
    assert run(con, state(dq={"test": False}))[0] == 160                     # test users out by default
    assert run(con, state(dq={"test": True, "flagged": True}))[0] == 180
    assert run(con, state(dq={"test": True, "inferred_plan": True}))[0] == 190
    # unknown_plan has no column here: ignored, not an error
    assert run(con, state(dq={"test": True, "unknown_plan": True}))[0] == 210


def test_cross_filter_adds_include_and_intersects(con):
    assert run(con, state(cross=[{"col": "country", "value": "EG"}]))[0] == 100
    st = state(dims={"country": {"values": ["EG", "SA"], "mode": "include"}}, cross=[{"col": "country", "value": "SA"}])
    assert run(con, st)[0] == 20
    st = state(dims={"country": {"values": ["SA"], "mode": "include"}}, cross=[{"col": "country", "value": "EG"}])
    assert run(con, st)[0] == 0


def test_filter_on_missing_column_is_reported_not_applied(con):
    total, _, _, na = run(con, state(dims={"plan_name": {"values": ["Basic"], "mode": "include"}}))
    assert total == 210 and na == ["plan_name"]


# ---------------------------------------------------------------- injection
@pytest.mark.parametrize("col", ["country; DROP TABLE t", 'country" OR 1=1 --', "country) OR (1=1", "Country",
                                 "", "1country", "count(*)", "country--"])
def test_injection_in_column_name_rejected(con, col):
    cols = dict(COLS, **{col: "str"})        # even if a hostile name were in the schema, the name rule stops it
    with pytest.raises(SQLSafetyError):
        build_where(state(dims={col: {"values": ["x"], "mode": "include"}}), cols)
    with pytest.raises(SQLSafetyError):
        quote_ident(col, COLS)


@pytest.mark.parametrize("payload", ["EG' OR '1'='1", "'); DROP TABLE t; --", "EG\" OR 1=1", "%' --"])
def test_injection_in_values_is_only_data(con, payload):
    total, w, p, _ = run(con, state(dims={"country": {"values": [payload], "mode": "include"}}))
    assert total == 0 and payload in p and payload not in w
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 6       # table still there


def test_bad_mode_value_types_and_ranges_rejected():
    with pytest.raises(SQLSafetyError):
        build_where(state(dims={"country": {"values": ["EG"], "mode": "both"}}), COLS)
    with pytest.raises(SQLSafetyError):
        build_where(state(dims={"country": {"values": [True], "mode": "include"}}), COLS)
    with pytest.raises(SQLSafetyError):
        build_where(state(dims={"country": {"values": [{"a": 1}], "mode": "include"}}), COLS)
    with pytest.raises(SQLSafetyError):
        build_where(state(ranges={"hour_utc": ("1; DROP", 5)}), COLS)
    with pytest.raises(SQLSafetyError):
        build_where(state(ranges={"country": (1, 5)}), COLS)
    with pytest.raises(SQLSafetyError):
        build_where(state(date_from="2026-01-01'; --", date_to="2026-02-01"), COLS, date_col="date")
    with pytest.raises(SQLSafetyError):
        build_where(state(dims={"hour_utc": {"values": ["1 OR 1=1"], "mode": "include"}}), COLS)


# ---------------------------------------------------------------- explorer builder
def test_aggregate_runs_and_is_correct(con):
    w, p, _ = build_where(state(), COLS, dq_flags=FLAGS)
    sql, params = build_aggregate("t", ["t"], COLS, "ttv", "sum", ["method"], w, p, order="value_desc")
    df = con.execute(sql, params).df()
    assert dict(zip(df["d0"], df["value"])) == {"card": 80.0, "wallet": 80.0, "carrier_billing": 50.0}
    assert df["value"].is_monotonic_decreasing
    sql, params = build_aggregate("t", ["t"], COLS, "ttv", "sum", ["date"], w, p, granularity="month", order="dim_asc")
    assert list(con.execute(sql, params).df()["value"]) == [30.0, 70.0, 110.0]
    sql, params = build_aggregate("t", ["t"], COLS, "ttv", "sum", ["country", "method"], w, p, top_n=1)
    assert set(con.execute(sql, params).df()["d0"]) == {"EG"}
    sql, params = build_aggregate("t", ["t"], COLS, "ttv", "last", ["method"], w, p, date_col="date")
    assert dict(con.execute(sql, params).fetchall()) == {"card": 40.0, "wallet": 60.0, "carrier_billing": 50.0}


@pytest.mark.parametrize("kw", [
    dict(table="t; DROP TABLE t"), dict(table="other"), dict(measure="ttv) FROM t; --"), dict(measure="nope"),
    dict(agg="sum); DROP TABLE t; --"), dict(agg="exec"), dict(dims=["country", "method", "date"]),
    dict(dims=["country; --"]), dict(order="value; DROP"), dict(top_n=-5), dict(top_n="10; --"),
    dict(granularity="day'); --", dims=["date"]), dict(measure="country", agg="sum")])
def test_aggregate_rejects_anything_not_whitelisted(kw):
    args = dict(table="t", measure="ttv", agg="sum", dims=["country"], order="value_desc", top_n=None, granularity="month")
    args.update(kw)
    with pytest.raises((SQLSafetyError, ValueError)):
        build_aggregate(args["table"], ["t"], COLS, args["measure"], args["agg"], args["dims"], "", [],
                        top_n=args["top_n"], order=args["order"], granularity=args["granularity"])


# ---------------------------------------------------------------- Athena guard
ALLOWED = {"acmeplus_kpi_dev", "acmeplus_gold_dev", "acmeplus_dq_dev"}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM acmeplus_kpi_dev.kpi_revenue_monthly",
    "WITH a AS (SELECT 1 x FROM acmeplus_gold_dev.dim_date) SELECT * FROM a",
    "SELECT p FROM UNNEST(sequence(0, 3)) AS t(p)",
    "SELECT 'DROP TABLE x; DELETE' AS harmless_text FROM acmeplus_dq_dev.dq_results",
    "SELECT * FROM acmeplus_kpi_dev.kpi_dictionary;",
])
def test_athena_guard_allows_read_only(sql):
    assert check_athena_select(sql, ALLOWED)


@pytest.mark.parametrize("sql", [
    "DROP TABLE acmeplus_gold_dev.fact_payment",
    "INSERT INTO acmeplus_dq_dev.dq_results VALUES (1)",
    "DELETE FROM acmeplus_gold_dev.dim_user",
    "UNLOAD (SELECT * FROM acmeplus_gold_dev.dim_user) TO 's3://x/' WITH (format = 'PARQUET')",
    "CREATE TABLE acmeplus_kpi_dev.x AS SELECT 1",
    "SELECT * FROM acmeplus_kpi_dev.v; DROP TABLE acmeplus_kpi_dev.v",
    "SELECT * FROM acmeplus_kpi_dev.v -- ok\n; DELETE FROM acmeplus_kpi_dev.v",
    "SELECT * FROM acmeplus_silver_dev.users",
    "SELECT * FROM acmeplus_kpi_dev.v JOIN other_db.secrets s ON 1 = 1",
    "SELECT * FROM acmeplus_kpi_dev.v, other_db.secrets",
    "SELECT * FROM awsdatacatalog.acmeplus_kpi_dev.v",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM some_table",
    "MSCK REPAIR TABLE acmeplus_gold_dev.fact_payment",
    "SELECT * FROM acmeplus_kpi_dev.v /* x */ ; GRANT ALL ON x TO y",
    "",
    "  ",
])
def test_athena_guard_rejects(sql):
    with pytest.raises(SQLSafetyError):
        check_athena_select(sql, ALLOWED)
