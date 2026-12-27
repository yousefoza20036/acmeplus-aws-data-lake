"""Check the rule files BEFORE they reach DynamoDB / Athena (no AWS needed, standard library only).

  config/*.json      the rows seed.py writes to DynamoDB (dl_etl_config, dl_dq_checks, dl_dq_flag_queries)
  sql/views/*.sql    the KPI views views.py creates in Athena

Run:   python3 validate_config.py                       exit 0 = all good, exit 1 = problems (listed one per line)
Test:  python3 validate_config.py --config-dir /tmp/x   check a copy instead of the real folder
Used by seed.py (refuses to write if a check fails) and by both GitHub workflows (before synth / deploy).

The rules are generic: they work for any client (acmeplus today, orcaplus later), never for one client only.
"""
import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Each config file: required keys + the keys that make one row unique (with "client").
TABLES = {
    "dl_etl_config": {"key": "config_key", "required": ["client", "config_key", "is_active", "updated_at"]},
    "dl_dq_checks": {"key": "check_id", "required": ["check_id", "check_name", "check_query", "client", "dimension",
                                                     "is_active", "severity", "target_table", "threshold"]},
    "dl_dq_flag_queries": {"key": "flag_id", "required": ["flag_id", "client", "select_query", "target_table",
                                                          "key_columns", "all_columns", "flag_reason", "is_active"]},
}
SEVERITIES = ["CRITICAL", "WARNING"]                 # the values used in dl_dq_checks.json today
SETTINGS_KEY = "pipeline#settings"
SETTINGS_REQUIRED_NUMBERS = ["max_files_per_run", "lock_timeout_minutes", "max_consecutive_failures"]
SETTINGS_OPTIONAL_NUMBERS = ["min_pending_files", "registry_ttl_days", "schedule_minutes"]
GATEKEEPER_REQUIRED = ["dataset", "extension", "format", "required_columns"]
SQL_FIELDS = ["check_query", "select_query", "select_sql"]        # every SQL text inside the config rows
FORBIDDEN_SQL = ["DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE", "MERGE"]
NAME_FIELDS = ["database", "target_table"]           # database / table names: must use {stage}
HARDCODED_STAGE = re.compile(r"[_-](dev|prod)\b", re.IGNORECASE)
ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")


class Report:
    """Collects problems as plain sentences: file, item, what is wrong."""

    def __init__(self):
        self.problems = []

    def add(self, file, item, text):
        where = f"{file}" + (f", item {item}" if item else "")
        self.problems.append(f"{where}: {text}")


def rel(path):
    """Short path inside the repo (config/x.json); the full path for a folder outside it (a test copy)."""
    try:
        r = os.path.relpath(path, HERE)
    except ValueError:                               # other drive on Windows
        return path
    return path if r.startswith("..") else r.replace(os.sep, "/")


def item_name(row, key, index):
    """'acmeplus / gatekeeper#users' or 'item #3' when the keys are missing."""
    if isinstance(row, dict) and isinstance(row.get("client"), str) and isinstance(row.get(key), str):
        return f"'{row['client']} / {row[key]}'"
    return f"#{index + 1}"


def is_pos_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def strip_sql(sql):
    """SQL without comments and quoted text, so a word inside 'a string' or -- a comment is not a match."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == c and sql[j + 1:j + 2] == c:   # '' = escaped quote
                    j += 2
                    continue
                if sql[j] == c:
                    break
                j += 1
            out.append(" ")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def check_sql(rep, file, item, sql, allow_view=False):
    if not isinstance(sql, str) or not sql.strip():
        rep.add(file, item, "the SQL is empty")
        return
    code = strip_sql(sql).upper()
    for word in FORBIDDEN_SQL:
        if re.search(rf"\b{word}\b", code):
            rep.add(file, item, f"the SQL contains {word}. Only read-only SQL (SELECT) is allowed here")
    for m in re.finditer(r"\bCREATE\b", code):
        if not (allow_view and re.match(r"CREATE\s+OR\s+REPLACE\s+VIEW\b", code[m.start():])):
            what = "only CREATE OR REPLACE VIEW is allowed in a view file" if allow_view else "CREATE is not allowed here"
            rep.add(file, item, f"the SQL contains CREATE: {what}")


def walk_strings(value, path=""):
    """Yield (path, text) for every string inside a row, nested lists/dicts included."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from walk_strings(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk_strings(v, f"{path}[{i}]")


def check_names(rep, file, item, row):
    """Database/table names use {stage}; nothing names a fixed _dev / _prod object."""
    for path, text in walk_strings(row):
        last = re.split(r"[.\[]", path)[-1] if path else ""
        if last in NAME_FIELDS and "{stage}" not in text:
            rep.add(file, item, f"'{path}' = '{text}' must use the {{stage}} placeholder (e.g. myclient_silver_{{stage}})")
        if HARDCODED_STAGE.search(text):
            rep.add(file, item, f"'{path}' has a hard-coded stage name ('{HARDCODED_STAGE.search(text).group(0)}'): use {{stage}} instead")


def check_etl(rep, file, rows):
    by_client = {}
    for i, row in enumerate(rows):
        key = row.get("config_key")
        if not isinstance(key, str):
            continue
        name = item_name(row, "config_key", i)
        kind, _, dataset = key.partition("#")
        by_client.setdefault(row.get("client"), []).append((kind, dataset, row, name))
        if kind == "gatekeeper":
            for k in GATEKEEPER_REQUIRED:
                if k not in row:
                    rep.add(file, name, f"a gatekeeper row needs '{k}'")
            cols = row.get("required_columns")
            if "required_columns" in row and not (isinstance(cols, list) and cols and all(isinstance(c, str) and c for c in cols)):
                rep.add(file, name, "'required_columns' must be a non-empty list of column names")
        if kind in ("gatekeeper", "silver") and "dataset" in row and row["dataset"] != dataset:
            rep.add(file, name, f"'dataset' is '{row['dataset']}' but the config_key says '{dataset}'")
        if kind == "silver" and "workers" in row and not is_pos_int(row["workers"]):
            rep.add(file, name, f"'workers' must be a whole number above 0 (found {row['workers']!r})")

    for client, items in by_client.items():
        settings = [r for _, _, r, _ in items if r.get("config_key") == SETTINGS_KEY]
        gk = {d for kind, d, _, _ in items if kind == "gatekeeper"}
        sv = {d for kind, d, _, _ in items if kind == "silver"}
        if not settings:
            if gk or sv:
                rep.add(file, f"'{client} / {SETTINGS_KEY}'", "this client has gatekeeper#/silver# rows but no settings row")
            continue
        s, sname = settings[0], f"'{client} / {SETTINGS_KEY}'"
        datasets = s.get("datasets")
        if not (isinstance(datasets, list) and datasets and all(isinstance(d, str) and d for d in datasets)):
            rep.add(file, sname, "'datasets' must be a non-empty list of dataset names")
            datasets = []
        for d in datasets:
            if d not in gk:
                rep.add(file, sname, f"dataset '{d}' is listed but there is no 'gatekeeper#{d}' row")
            if d not in sv:
                rep.add(file, sname, f"dataset '{d}' is listed but there is no 'silver#{d}' row")
        for d in sorted((gk | sv) - set(datasets)):
            rep.add(file, sname, f"there is a gatekeeper#/silver# row for '{d}' but 'datasets' does not list it")
        for k in SETTINGS_REQUIRED_NUMBERS:
            if k not in s:
                rep.add(file, sname, f"'{k}' is missing (a whole number above 0)")
        for k in SETTINGS_REQUIRED_NUMBERS + SETTINGS_OPTIONAL_NUMBERS:
            if k in s and not is_pos_int(s[k]):
                rep.add(file, sname, f"'{k}' must be a whole number above 0 (found {s[k]!r})")


def check_checks(rep, file, rows):
    for i, row in enumerate(rows):
        name = item_name(row, "check_id", i)
        if "severity" in row and row["severity"] not in SEVERITIES:
            rep.add(file, name, f"'severity' is {row['severity']!r}: use one of {', '.join(SEVERITIES)}")


def check_flags(rep, file, rows):
    for i, row in enumerate(rows):
        name = item_name(row, "flag_id", i)
        cols = {}
        for k in ("key_columns", "all_columns"):
            v = row.get(k)
            if k in row and not (isinstance(v, list) and v and all(isinstance(c, str) and c for c in v)):
                rep.add(file, name, f"'{k}' must be a non-empty list of column names")
            elif k in row:
                cols[k] = v
        if len(cols) == 2:
            missing = [c for c in cols["key_columns"] if c not in cols["all_columns"]]
            if missing:
                rep.add(file, name, f"key column(s) {missing} are not in 'all_columns'")


EXTRA = {"dl_etl_config": check_etl, "dl_dq_checks": check_checks, "dl_dq_flag_queries": check_flags}


def check_config_file(rep, path):
    file, table = rel(path), os.path.basename(path)[:-5]
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
    except json.JSONDecodeError as e:
        rep.add(file, None, f"is not valid JSON (line {e.lineno}, column {e.colno}: {e.msg})")
        return 0
    if not isinstance(rows, list):
        rep.add(file, None, "must be a JSON list [ ... ] of items")
        return 0
    if not all(isinstance(r, dict) for r in rows):
        bad = [i + 1 for i, r in enumerate(rows) if not isinstance(r, dict)]
        rep.add(file, None, f"every item must be an object {{ ... }} (not: item(s) #{bad})")
        return len(rows)

    spec = TABLES.get(table)
    seen = {}
    for i, row in enumerate(rows):
        name = item_name(row, spec["key"], i) if spec else f"#{i + 1}"
        if spec:
            for k in spec["required"]:
                if k not in row:
                    rep.add(file, name, f"the key '{k}' is missing")
            ident = (row.get("client"), row.get(spec["key"]))
            if all(isinstance(x, str) for x in ident):
                if ident in seen:
                    rep.add(file, name, f"duplicate: items #{seen[ident]} and #{i + 1} have the same client + {spec['key']}")
                else:
                    seen[ident] = i + 1
        if "is_active" in row and not isinstance(row["is_active"], bool):
            rep.add(file, name, f"'is_active' must be true or false without quotes (found {row['is_active']!r})")
        for k in SQL_FIELDS:
            if k in row:
                check_sql(rep, file, name, row[k])
        check_names(rep, file, name, row)
    if spec:
        EXTRA[table](rep, file, rows)
    return len(rows)


def check_view_file(rep, path):
    file = rel(path)
    with open(path, encoding="utf-8") as f:
        sql = f.read()
    check_sql(rep, file, None, sql, allow_view=True)
    code = strip_sql(sql)
    m = HARDCODED_STAGE.search(code)
    if m:
        rep.add(file, None, f"has a hard-coded stage name ('{m.group(0)}'): use {{stage}} instead")


def check_secrets(rep, folder):
    """No AWS account IDs and no Slack webhooks anywhere in config/ or sql/."""
    for path in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for no, line in enumerate(f, 1):
                if ACCOUNT_ID.search(line):
                    rep.add(rel(path), None, f"line {no} has a 12-digit number (an AWS account ID?). Account IDs must not be in the repo")
                if "hooks.slack.com" in line.lower():
                    rep.add(rel(path), None, f"line {no} has a Slack webhook (hooks.slack.com). Webhooks are secrets")


def validate(config_dir, sql_dir):
    """Return (problems, summary). Used by main() and by seed.py."""
    rep = Report()
    configs = sorted(glob.glob(os.path.join(config_dir, "*.json")))
    views = sorted(glob.glob(os.path.join(sql_dir, "*.sql")))
    if not configs:
        rep.add(rel(config_dir), None, "no *.json config files found")
    items = sum(check_config_file(rep, p) for p in configs)
    for p in views:
        check_view_file(rep, p)
    for folder in (config_dir, sql_dir):
        if os.path.isdir(folder):
            check_secrets(rep, folder)
    summary = f"{len(configs)} config file(s) with {items} item(s), {len(views)} SQL view file(s)"
    return rep.problems, summary


def run(config_dir, sql_dir):
    """Print the result; return 0 (all good) or 1 (problems)."""
    problems, summary = validate(config_dir, sql_dir)
    if problems:
        print(f"CONFIG CHECK FAILED: {len(problems)} problem(s) in {summary}:\n")
        for p in problems:
            print(f"  - {p}")
        print("\nFix the file(s) above and run again:  python3 validate_config.py")
        return 1
    print(f"CONFIG CHECK OK: {summary}. No problems found.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Check config/*.json and sql/views/*.sql before seed / deploy.")
    p.add_argument("--config-dir", default=os.path.join(HERE, "config"), help="folder with the *.json config files")
    p.add_argument("--sql-dir", default=os.path.join(HERE, "sql", "views"), help="folder with the *.sql view files")
    a = p.parse_args(argv)
    return run(a.config_dir, a.sql_dir)


if __name__ == "__main__":
    sys.exit(main())
