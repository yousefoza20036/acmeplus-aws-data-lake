"""Settings + semantic layer (dashboard/semantic.yaml). Works without the file (safe defaults)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DASHBOARD_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SEMANTIC = DASHBOARD_DIR / "semantic.yaml"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")       # client / database / dataset names
FORMATS = {"currency", "percent", "int", "float", "text"}
AGGS = {"sum", "avg", "min", "max", "last", "count", "count_distinct", "median"}

DEFAULTS = {
    "client": "acmeplus", "title": "Acme Plus", "stage": "dev", "currency": "USD",
    "aws": {"profile_env": "ACMEPLUS_AWS_PROFILE", "default_profile": "acmeplus-readonly",
            "region": "eu-north-1", "workgroup": "{client}-{stage}",
            "lake_bucket": "acmeplus-lake-oza-2026-{stage}"},          # read by sync.py's "anything new?" check
    "databases": {"kpi": "{client}_kpi_{stage}", "gold": "{client}_gold_{stage}", "dq": "{client}_dq_{stage}"},
    "dq_flags": {"flagged": "is_dq_flagged", "unknown_plan": "is_unknown_plan",
                 "inferred_plan": "plan_inferred", "test": "is_test_user"},
    "filters": {"order": [], "hide": [], "ranges": [], "max_values": 300},
    "columns": {},
}


class ConfigError(ValueError):
    pass


@dataclass
class Settings:
    client: str
    title: str
    stage: str
    currency: str
    region: str
    workgroup: str
    profile_env: str
    default_profile: str
    databases: dict[str, str]
    dq_flags: dict[str, str]
    filters: dict
    columns: dict[str, dict] = field(default_factory=dict)
    source: str = "defaults"
    lake_bucket: str = ""

    # ---------- semantic helpers ----------
    def col(self, name: str) -> dict:
        return self.columns.get(name, {})

    def label(self, name: str) -> str:
        return self.col(name).get("label") or name.replace("_", " ").capitalize()

    def fmt(self, name: str, dtype: str | None = None) -> str:
        f = self.col(name).get("format")
        if f:
            return f
        if re.search(r"(_rate|_share|_pct)$", name):
            return "percent"
        if dtype == "int":
            return "int"
        if dtype == "float":
            return "float"
        return "text"

    def agg(self, name: str) -> str:
        a = self.col(name).get("agg")
        if a:
            return a
        return "avg" if self.fmt(name) == "percent" else "sum"

    def group(self, name: str) -> str:
        """Filter-bar group of a column (semantic.yaml 'group:'); unknown columns go to 'Other'."""
        return str(self.col(name).get("group") or "Other")

    @property
    def groups(self) -> list[str]:
        g = [str(x) for x in (self.filters.get("groups") or [])]
        return g + ([] if "Other" in g else ["Other"])

    def role(self, name: str, dtype: str) -> str:
        r = self.col(name).get("role")
        if r in ("dimension", "measure"):
            return r
        return "measure" if dtype in ("int", "float") else "dimension"

    @property
    def profile(self) -> str:
        return os.environ.get(self.profile_env, "").strip() or self.default_profile

    @property
    def allowed_databases(self) -> set[str]:
        return set(self.databases.values())

    @property
    def data_dir(self) -> Path:
        return DASHBOARD_DIR / "data" / self.client


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_settings(path: str | Path | None = None) -> Settings:
    """Read semantic.yaml (or DASHBOARD_SEMANTIC), apply DASHBOARD_CLIENT, check every name."""
    path = Path(path or os.environ.get("DASHBOARD_SEMANTIC") or DEFAULT_SEMANTIC)
    raw, source = {}, "defaults"
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ConfigError(f"{path.name}: the top level must be a mapping")
        source = path.name
    cfg = _merge(DEFAULTS, raw)
    if os.environ.get("DASHBOARD_CLIENT"):
        cfg["client"] = os.environ["DASHBOARD_CLIENT"].strip().lower()
    client, stage = str(cfg["client"]), str(cfg["stage"])
    for what, value in (("client", client), ("stage", stage)):
        if not NAME_RE.match(value):
            raise ConfigError(f"{what} '{value}' must be lower-case letters, digits, _")

    def fill(t: str) -> str:
        return str(t).format(client=client, stage=stage)

    dbs = {k: fill(v) for k, v in cfg["databases"].items()}
    for k, v in dbs.items():
        if not NAME_RE.match(v):
            raise ConfigError(f"database {k}='{v}' is not a valid name")
    workgroup = fill(cfg["aws"]["workgroup"])
    lake_bucket = os.environ.get("DASHBOARD_LAKE_BUCKET", "").strip() or fill(cfg["aws"].get("lake_bucket", ""))
    if lake_bucket and not re.match(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", lake_bucket):
        raise ConfigError(f"lake_bucket '{lake_bucket}' is not a valid bucket name")
    if not re.match(r"^[A-Za-z0-9._-]{1,128}$", workgroup):
        raise ConfigError(f"workgroup '{workgroup}' is not a valid name")
    columns = cfg.get("columns") or {}
    for name, spec in columns.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"columns.{name} must be a mapping")
        if spec.get("format") and spec["format"] not in FORMATS:
            raise ConfigError(f"columns.{name}.format '{spec['format']}' not in {sorted(FORMATS)}")
        if spec.get("agg") and spec["agg"] not in AGGS:
            raise ConfigError(f"columns.{name}.agg '{spec['agg']}' not in {sorted(AGGS)}")
        if spec.get("role") and spec["role"] not in ("dimension", "measure"):
            raise ConfigError(f"columns.{name}.role must be dimension or measure")
    title = str(cfg.get("title") or client)
    if os.environ.get("DASHBOARD_CLIENT") and client != DEFAULTS["client"] and title == DEFAULTS["title"]:
        title = client.replace("plus", " Plus").title()
    return Settings(client=client, title=title, stage=stage, currency=str(cfg["currency"]),
                    region=str(cfg["aws"]["region"]), workgroup=workgroup,
                    profile_env=str(cfg["aws"]["profile_env"]), default_profile=str(cfg["aws"]["default_profile"]),
                    databases=dbs, dq_flags=dict(cfg["dq_flags"]), filters=dict(cfg["filters"]),
                    columns=columns, source=source, lake_bucket=lake_bucket)
