"""SQL safety + builders.

Rules (tested in dashboard/tests/test_sql.py):
  * Athena: one statement, SELECT / WITH only, no write / DDL keyword, every <db>.<table> in the allowed list.
  * DuckDB: column names only from the dataset's discovered schema (whitelist), quoted;
            values ALWAYS bound as parameters (?), never formatted into the SQL text.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable

IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
GRANULARITIES = {"day", "week", "month", "quarter"}
AGG_SQL = {"sum": "SUM({c})", "avg": "AVG({c})", "min": "MIN({c})", "max": "MAX({c})", "median": "MEDIAN({c})",
           "count": "COUNT({c})", "count_distinct": "COUNT(DISTINCT {c})"}
AGGS = set(AGG_SQL) | {"last"}
MAX_VALUES = 1000


class SQLSafetyError(ValueError):
    """Raised for anything that is not provably safe. The query never runs."""


# ---------------------------------------------------------------- Athena guard
_FORBIDDEN = ("insert", "update", "delete", "merge", "create", "drop", "alter", "truncate", "unload", "grant",
              "revoke", "call", "msck", "repair", "optimize", "vacuum", "execute", "prepare", "deallocate",
              "set", "reset", "use", "comment", "analyze", "refresh", "start", "commit", "rollback")
_TABLE_REF = re.compile(r'\b(?:from|join)\s+("?[\w$]+"?)\s*\.\s*("?[\w$]+"?)(\s*\.\s*"?[\w$]+"?)?', re.I)
_BARE_FROM = re.compile(r'\b(?:from|join)\s+"?([A-Za-z_][\w$]*)"?(?![\w$"])(?!\s*[.(])', re.I)
_COMMA_JOIN = re.compile(r'\bfrom\s+[\w."$]+(?:\s+(?:as\s+)?(?!where\b|group\b|order\b|limit\b)[A-Za-z_]\w*)?\s*,', re.I)


def _strip_comments_and_strings(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)       # literals cannot hide keywords from the checks


def check_athena_select(sql: str, allowed_databases: Iterable[str]) -> str:
    """Return the SQL (trimmed) if it is a single read-only SELECT on allowed databases, else raise."""
    if not isinstance(sql, str) or not sql.strip():
        raise SQLSafetyError("empty query")
    allowed = {d.lower() for d in allowed_databases}
    body = _strip_comments_and_strings(sql).strip()
    if body.endswith(";"):
        body = body[:-1].rstrip()
    if ";" in body:
        raise SQLSafetyError("only one statement is allowed")
    first = re.match(r"\s*\(?\s*(\w+)", body)
    if not first or first.group(1).lower() not in ("select", "with"):
        raise SQLSafetyError("only SELECT / WITH queries are allowed")
    words = set(re.findall(r"[a-z_]+", body.lower()))
    bad = sorted(words.intersection(_FORBIDDEN))
    if bad:
        raise SQLSafetyError(f"forbidden keyword(s): {bad}")
    if re.search(r"\binformation_schema\b|\bsystem\b\s*\.", body, re.I):
        raise SQLSafetyError("catalog / system tables are not allowed")
    if _COMMA_JOIN.search(body):
        raise SQLSafetyError("comma joins (FROM a, b) are not allowed: use JOIN")
    ctes = {m.lower() for m in re.findall(r"(?:\bwith\b|,)\s*([A-Za-z_]\w*)\s+as\s*\(", body, re.I)}
    for m in _TABLE_REF.finditer(body):
        if m.group(3):
            raise SQLSafetyError("catalog-qualified names (a.b.c) are not allowed")
        db = m.group(1).strip('"').lower()
        if db not in allowed:
            raise SQLSafetyError(f"database '{db}' is not in the allowed list {sorted(allowed)}")
    for m in _BARE_FROM.finditer(body):
        name = m.group(1).lower()
        if name not in ctes and name not in ("unnest", "lateral", "select", "values"):
            raise SQLSafetyError(f"table '{name}' must be written as <database>.<table>")
    return sql.strip().rstrip(";")


# ---------------------------------------------------------------- DuckDB helpers
def quote_ident(name: str, allowed: Iterable[str]) -> str:
    """Quote a column name that is in the whitelist (the dataset schema). Anything else is rejected."""
    if not isinstance(name, str) or name not in set(allowed) or not IDENT_RE.match(name):
        raise SQLSafetyError(f"unknown column: {name!r}")
    return f'"{name}"'


def _value(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        raise SQLSafetyError(f"unsupported filter value: {v!r}")
    if isinstance(v, (str, int, float, dt.date)):
        return v
    raise SQLSafetyError(f"unsupported filter value type: {type(v).__name__}")


def time_bucket(col_sql: str, granularity: str) -> str:
    if granularity not in GRANULARITIES:
        raise SQLSafetyError(f"unknown granularity: {granularity!r}")
    if granularity == "day":
        return f"CAST({col_sql} AS DATE)"
    return f"CAST(date_trunc('{granularity}', {col_sql}) AS DATE)"


def _as_date(v: Any) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    try:                       # strict: exactly YYYY-MM-DD, nothing trimmed or guessed
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)):
            raise ValueError(v)
        return dt.date.fromisoformat(str(v))
    except ValueError as e:
        raise SQLSafetyError(f"bad date: {v!r}") from e


def build_where(state: dict, columns: dict[str, str], *, date_col: str | None = None, grain: str | None = None,
                dq_flags: dict[str, str] | None = None, date_range: tuple | None = None,
                skip: Iterable[str] = ()) -> tuple[str, list, list[str]]:
    """Filter state -> (" WHERE ...", params, not_applicable).

    state keys: date_from, date_to, dims {col: {values, mode}}, ranges {col: [lo, hi]}, dq {...}, cross [{col, value}]
    columns: the dataset schema {name: type}; only these names may appear in the SQL.
    not_applicable: filter columns the dataset does not have (shown as a note, never an error).
    """
    allowed = set(columns)
    skip = set(skip)
    clauses, params, na = [], [], []

    # date range
    if date_col and date_col not in skip:
        rng = date_range or (state.get("date_from"), state.get("date_to"))
        if rng and rng[0] and rng[1]:
            lo, hi = _as_date(rng[0]), _as_date(rng[1])
            if lo > hi:
                lo, hi = hi, lo
            if grain == "month":
                lo = lo.replace(day=1)
            elif grain == "period":
                lo = lo - dt.timedelta(days=lo.weekday())
                lo = min(lo, lo.replace(day=1))
            c = quote_ident(date_col, allowed)
            clauses.append(f"CAST({c} AS DATE) BETWEEN ? AND ?")
            params += [lo, hi]

    # categorical include / exclude (cross-filters add to "include")
    dims: dict[str, dict] = {k: {"values": list(v.get("values", [])), "mode": v.get("mode", "include")}
                             for k, v in (state.get("dims") or {}).items()}
    for cf in state.get("cross") or []:
        d = dims.setdefault(cf["col"], {"values": [], "mode": "include"})
        if d["mode"] == "include":
            d["values"] = [cf["value"]] if not d["values"] else [x for x in d["values"] if x == cf["value"]] or ["\x00none"]
        else:
            dims[cf["col"]] = {"values": [cf["value"]], "mode": "include"}
    for col, spec in sorted(dims.items()):
        values = spec["values"]
        if not values or col in skip:
            continue
        if col not in allowed:
            na.append(col)
            continue
        if spec["mode"] not in ("include", "exclude"):
            raise SQLSafetyError(f"bad mode for {col}: {spec['mode']!r}")
        if len(values) > MAX_VALUES:
            raise SQLSafetyError(f"too many values for {col}")
        c = quote_ident(col, allowed)
        marks = ", ".join("?" for _ in values)
        typed = [_value(v) for v in values]
        if columns[col] == "int":
            try:
                typed = [int(v) for v in typed]
            except (TypeError, ValueError) as e:
                raise SQLSafetyError(f"{col} needs whole numbers") from e
        else:
            typed = [str(v) for v in typed]
            c = f"CAST({c} AS VARCHAR)"
        if spec["mode"] == "include":
            clauses.append(f"{c} IN ({marks})")
        else:
            clauses.append(f"({c} NOT IN ({marks}) OR {c} IS NULL)")
        params += typed

    # numeric ranges
    for col, rng in sorted((state.get("ranges") or {}).items()):
        if col in skip or rng is None:
            continue
        if col not in allowed:
            na.append(col)
            continue
        if columns[col] not in ("int", "float"):
            raise SQLSafetyError(f"{col} is not numeric")
        lo, hi = rng
        for v in (lo, hi):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise SQLSafetyError(f"range for {col} must be numbers")
        clauses.append(f"{quote_ident(col, allowed)} BETWEEN ? AND ?")
        params += [min(lo, hi), max(lo, hi)]

    # data-quality toggles -> flag columns (only when the dataset has the column)
    dq = state.get("dq") or {}
    flags = dq_flags or {}
    for key in ("flagged", "unknown_plan", "inferred_plan"):
        col = flags.get(key)
        if dq.get(key) and col and col in allowed:
            clauses.append(f"COALESCE({quote_ident(col, allowed)}, 0) = 0")
    col = flags.get("test")
    if col and col in allowed and not dq.get("test", False):
        clauses.append(f"COALESCE({quote_ident(col, allowed)}, 0) = 0")

    sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return sql, params, sorted(set(na))


def agg_expr(measure: str, agg: str, columns: dict[str, str]) -> str:
    if agg not in AGG_SQL:
        raise SQLSafetyError(f"unknown aggregation: {agg!r}")
    c = quote_ident(measure, columns)
    if agg in ("sum", "avg", "median") and columns[measure] not in ("int", "float"):
        raise SQLSafetyError(f"{agg} needs a numeric column, {measure} is {columns[measure]}")
    return AGG_SQL[agg].format(c=c)


def build_aggregate(table: str, tables: Iterable[str], columns: dict[str, str], measure: str, agg: str,
                    dims: list[str], where: str, params: list, *, date_col: str | None = None,
                    granularity: str = "month", top_n: int | None = None, order: str = "value_desc",
                    limit: int = 5000) -> tuple[str, list]:
    """Explorer / chart query: one measure, an aggregation, up to 2 dimensions (date = time bucket)."""
    if table not in set(tables) or not IDENT_RE.match(table):
        raise SQLSafetyError(f"unknown dataset: {table!r}")
    if agg not in AGGS:
        raise SQLSafetyError(f"unknown aggregation: {agg!r}")
    if len(dims) > 2:
        raise SQLSafetyError("at most 2 dimensions")
    if order not in ("value_desc", "value_asc", "dim_asc", "dim_desc"):
        raise SQLSafetyError(f"bad sort: {order!r}")
    top_n = None if top_n in (None, 0) else int(top_n)
    if top_n is not None and not 1 <= top_n <= 1000:
        raise SQLSafetyError("top N must be 1..1000")
    limit = int(limit)
    if not 1 <= limit <= 100000:
        raise SQLSafetyError("bad limit")
    quote_ident(measure, columns)
    dim_sql, names = [], []
    for i, d in enumerate(dims):
        q = quote_ident(d, columns)
        expr = time_bucket(q, granularity) if columns[d] in ("date", "ts") else q
        dim_sql.append(f"{expr} AS d{i}")
        names.append(f"d{i}")
    src = f'"{table}"'
    if agg == "last":
        if not date_col or date_col not in columns:
            agg_sql = agg_expr(measure, "sum", columns)
        else:
            dc = quote_ident(date_col, columns)
            inner_dims = ", ".join(dim_sql + [f"CAST({dc} AS DATE) AS __d"])
            group_inner = ", ".join(names + ["__d"])
            src = (f"(SELECT {inner_dims}, SUM({quote_ident(measure, columns)}) AS __v FROM \"{table}\"{where} "
                   f"GROUP BY {group_inner}) AS s")
            sel = ", ".join(names + ["arg_max(__v, __d) AS value"]) if names else "arg_max(__v, __d) AS value"
            sql = f"SELECT {sel} FROM {src}" + (f" GROUP BY {', '.join(names)}" if names else "")
            return _order_top(sql, names, order, top_n, limit), list(params)
    else:
        agg_sql = agg_expr(measure, agg, columns)
    sel = ", ".join(dim_sql + [f"{agg_sql} AS value"])
    sql = f"SELECT {sel} FROM {src}{where}" + (f" GROUP BY {', '.join(names)}" if names else "")
    return _order_top(sql, names, order, top_n, limit), list(params)


def _order_top(sql: str, names: list[str], order: str, top_n: int | None, limit: int) -> str:
    if top_n and names:
        sql = (f"WITH a AS ({sql}), t AS (SELECT d0 FROM a GROUP BY d0 ORDER BY SUM(value) DESC NULLS LAST "
               f"LIMIT {top_n}) SELECT a.* FROM a JOIN t USING (d0)")
    if not names:
        return f"{sql} LIMIT {limit}"
    ob = {"value_desc": "value DESC NULLS LAST", "value_asc": "value ASC NULLS LAST",
          "dim_asc": ", ".join(names), "dim_desc": ", ".join(f"{n} DESC" for n in names)}[order]
    return f"SELECT * FROM ({sql}) ORDER BY {ob} LIMIT {limit}"
