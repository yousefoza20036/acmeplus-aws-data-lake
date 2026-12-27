"""semantic.yaml loading, second client by config only, demo data = live schema, sync queries are safe."""
import datetime as dt
import re
from pathlib import Path

import pandas as pd
import pytest

from lib.config import ConfigError, load_settings
from lib.schema import DATASETS, conform
from lib.sql import check_athena_select

DASH = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- semantic.yaml
def test_semantic_yaml_loads(monkeypatch):
    monkeypatch.delenv("DASHBOARD_CLIENT", raising=False)
    s = load_settings()
    assert s.source == "semantic.yaml" and s.client == "acmeplus"
    assert s.databases == {"kpi": "acmeplus_kpi_dev", "gold": "acmeplus_gold_dev", "dq": "acmeplus_dq_dev"}
    assert s.workgroup == "acmeplus-dev"
    assert s.label("ttv") == "TTV reported" and s.fmt("ttv") == "currency" and s.agg("ttv") == "sum"
    assert s.fmt("success_rate") == "percent" and s.agg("mrr") == "last"
    assert s.role("hour_utc", "int") == "dimension" and s.role("ttv", "float") == "measure"
    # a column NOT in the file still works: inferred from its type / name
    assert s.label("brand_new_col") == "Brand new col" and s.fmt("x_share") == "percent" and s.fmt("n", "int") == "int"


def test_second_client_by_config_only(monkeypatch):
    monkeypatch.setenv("DASHBOARD_CLIENT", "orcaplus")
    s = load_settings()
    assert s.client == "orcaplus" and s.workgroup == "orcaplus-dev"
    assert s.allowed_databases == {"orcaplus_kpi_dev", "orcaplus_gold_dev", "orcaplus_dq_dev"}
    assert s.data_dir.name == "orcaplus"
    import sync
    for name in DATASETS:
        sql = sync.dataset_sql(name, s)
        assert "acmeplus" not in sql and check_athena_select(sql, s.allowed_databases)


def test_profile_comes_from_env(monkeypatch):
    monkeypatch.setenv("ACMEPLUS_AWS_PROFILE", "my-readonly")
    assert load_settings().profile == "my-readonly"
    monkeypatch.delenv("ACMEPLUS_AWS_PROFILE")
    assert load_settings().profile == "acmeplus-readonly"


def test_no_semantic_file_uses_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_CLIENT", raising=False)
    s = load_settings(tmp_path / "missing.yaml")
    assert s.source == "defaults" and s.databases["kpi"] == "acmeplus_kpi_dev"


@pytest.mark.parametrize("text", [
    "client: 'acme; drop'\n", "columns:\n  ttv: {format: money}\n", "columns:\n  ttv: {agg: explode}\n",
    "databases:\n  kpi: 'x.y'\n", "aws:\n  workgroup: 'bad wg!'\n", "- a list\n"])
def test_bad_semantic_rejected(tmp_path, monkeypatch, text):
    monkeypatch.delenv("DASHBOARD_CLIENT", raising=False)
    f = tmp_path / "semantic.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f)


# ---------------------------------------------------------------- demo data
TYPES = {"str": "string", "int": "Int64", "float": "Float64", "date": "datetime64[ms]", "ts": "datetime64[ms]"}


def test_demo_matches_contract(demo):
    assert set(demo) == set(DATASETS)
    for name, df in demo.items():
        cols = DATASETS[name]["columns"]
        assert list(df.columns) == list(cols), name
        for c, t in cols.items():
            assert str(df[c].dtype) == TYPES[t], f"{name}.{c}: {df[c].dtype} != {t}"
        assert len(df) > 0, f"{name} is empty"


def test_demo_ends_yesterday_and_is_consistent(demo):
    last = pd.Timestamp(demo["payments_daily"]["date"].max()).date()
    assert last == dt.date.today() - dt.timedelta(days=1)
    pay = demo["payments_daily"]["ttv"].sum()
    kpi = demo["kpi_revenue_monthly"]["ttv_reported"].sum()
    assert abs(pay - kpi) < 0.01                                  # same logic, two paths, same total
    sub = demo["subscription_events_daily"]
    assert sub["billable_acquisitions"].sum() == demo["kpi_subscriptions_daily"]["billable_acquisitions"].sum()
    assert (demo["cohort_retention"]["retained"] <= demo["cohort_retention"]["eligible"]).all()


def test_conform_rejects_missing_columns():
    with pytest.raises(ValueError, match="missing"):
        conform(pd.DataFrame({"date": ["2026-01-01"]}), "payments_daily")


# ---------------------------------------------------------------- sync (no AWS)
def test_every_sync_query_is_read_only_and_allowed():
    import sync
    s = load_settings()
    for name in DATASETS:
        check_athena_select(sync.dataset_sql(name, s), s.allowed_databases)
    files = {p.stem for p in (DASH / "queries").glob("*.sql")}
    assert files == {n for n, spec in DATASETS.items() if spec["kind"] != "kpi"}


def test_sync_without_profile_fails_cleanly(monkeypatch):
    import sync
    monkeypatch.setenv("ACMEPLUS_AWS_PROFILE", "dashboard-tests-no-such-profile")
    s = load_settings()
    assert sync.profile_available(s) is False
    with pytest.raises(sync.SyncError, match="not found"):
        sync.run_sync(s, only=["kpi_dictionary"])


# ---------------------------------------------------------------- repo hygiene
SECRET_PATTERNS = [r"AKIA[0-9A-Z]{16}", r"(?<!\d)\d{12}(?!\d)", r"hooks\.slack\.com", r"aws_secret_access_key",
                   r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}"]


def _files():
    skip = {".venv", "data", "__pycache__", ".pytest_cache"}
    return [p for p in DASH.rglob("*") if p.is_file() and not (set(p.relative_to(DASH).parts) & skip)
            and p.suffix in {".py", ".sql", ".yaml", ".txt", ".md", ".toml", ".json"}]


def test_no_secrets_or_banned_words_in_dashboard_files():
    banned = [r"\bTL\b", r"team\s*lead"]
    for f in _files():
        text = f.read_text(encoding="utf-8")
        if f.name == Path(__file__).name:
            continue
        for pat in SECRET_PATTERNS:
            assert not re.search(pat, text), f"{f.name}: matches {pat}"
        for pat in banned:
            assert not re.search(pat, text, re.I if "lead" in pat else 0), f"{f.name}: banned word"
