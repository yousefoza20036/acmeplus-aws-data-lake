"""dashboard/hosting/lake_sources.json must be complete: the hosted copy's read grants are built from it
(cdk/lib/dashboard-stack.ts), so a dataset, view or table missing here = an AccessDenied banner on AWS.

No AWS: the SQL of every synced dataset is followed through the view definitions in sql/views/*.sql (exported from the
catalog) down to real tables, which must all be in the file. Regenerate it after a change, read-only:
    dashboard\\.venv\\Scripts\\python.exe dashboard\\hosting\\lake_sources.py
"""
import json
import re
from pathlib import Path

import sync
from lib.config import load_settings
from lib.schema import DATASETS

DASH = Path(__file__).resolve().parent.parent
SOURCES = json.loads((DASH / "hosting" / "lake_sources.json").read_text(encoding="utf-8"))
VIEWS = DASH.parent / "sql" / "views"
LAYER_FOLDERS = ("gold/", "silver/", "dq/", "reference/")       # same as cdk/lib/dashboard-stack.ts


def _refs(sql: str, settings) -> set[tuple[str, str]]:
    stage = settings.stage
    pat = re.compile(rf"\b{settings.client}_([a-z]+)_(?:{stage}|\{{stage\}})\.([a-z_0-9]+)\b")
    return set(pat.findall(sql))


def _base_tables(layer: str, name: str, settings, seen: set) -> set[str]:
    """Follow a view through sql/views/<name>.sql; a name without a view file is a real table."""
    if (layer, name) in seen:
        return set()
    seen.add((layer, name))
    view = VIEWS / f"{name}.sql"
    if not view.exists():
        return {f"{layer}.{name}"}
    out = set()
    for l2, n2 in _refs(view.read_text(encoding="utf-8"), settings):
        out |= _base_tables(l2, n2, settings, seen)
    return out


def test_every_dataset_is_listed():
    assert set(SOURCES["datasets"]) == set(DATASETS)


def test_every_table_named_in_the_sql_is_listed_with_its_folder():
    settings = load_settings()
    missing = {}
    for ds in DATASETS:
        static = set()
        for layer, name in _refs(sync.dataset_sql(ds, settings), settings):
            static |= _base_tables(layer, name, settings, set())
        listed = set(SOURCES["datasets"][ds]["tables"])
        if static - listed:
            missing[ds] = sorted(static - listed)
    assert not missing, f"regenerate dashboard/hosting/lake_sources.json: {missing}"
    assert all(SOURCES["tables"].get(t) for d in SOURCES["datasets"].values() for t in d["tables"])


def test_folders_outside_the_layers_are_exact_table_folders():
    """kpi_data_quality reads quarantine tables: their exact folders, never all of quarantine/ (rejected raw files)."""
    extra = sorted({f for f in SOURCES["tables"].values() if not f.startswith(LAYER_FOLDERS)})
    assert extra == ["quarantine/subscription_events/", "quarantine/usage_events/", "quarantine/users/"]
    assert set(SOURCES["datasets"]["kpi_data_quality"]["tables"]) >= {
        "silver.quarantine_subscription_events", "silver.quarantine_usage_events", "silver.quarantine_users"}


def test_layers_are_the_granted_databases():
    layers = {layer for d in SOURCES["datasets"].values() for layer in d["layers"]}
    assert layers == {"dq", "gold", "kpi", "silver"}


def test_views_on_the_way_are_listed():
    """sync.py's "anything new?" check compares the change times of these views (views.py changes them)."""
    settings = load_settings()

    def views_of(layer, name, seen):
        if (layer, name) in seen:
            return set()
        seen.add((layer, name))
        view = VIEWS / f"{name}.sql"
        if not view.exists():
            return set()
        out = {f"{layer}.{name}"}
        for l2, n2 in _refs(view.read_text(encoding="utf-8"), settings):
            out |= views_of(l2, n2, seen)
        return out

    for ds in DATASETS:
        static = set()
        for layer, name in _refs(sync.dataset_sql(ds, settings), settings):
            static |= views_of(layer, name, set())
        assert set(SOURCES["datasets"][ds]["views"]) == static, ds
