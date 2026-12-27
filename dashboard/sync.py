"""Refresh the dashboard's local data from Athena (the ONLY place the dashboard talks to AWS).

What it does, per dataset in lib/schema.py:
  1. builds a SELECT (dashboard/queries/<name>.sql, or SELECT * FROM <kpi_db>.<view> for KPI views)
  2. checks it is read-only and only touches the allowed databases (lib/sql.check_athena_select)
  3. runs it in the Athena workgroup from semantic.yaml, with the AWS profile named by ACMEPLUS_AWS_PROFILE
  4. writes dashboard/data/<client>/<name>.parquet and a manifest.json (rows, refreshed_at, bytes scanned)
A dataset that fails keeps its previous Parquet file; the manifest says what failed.

SMART REFRESH (smart_refresh: the app's button, and this script by default): first a fast "anything new?" check
WITHOUT Athena (one glue:GetTables per database + one S3 list per non-Iceberg folder, about a second), then Athena runs
only for the datasets whose tables, views or SQL changed; their new files are swapped in together at the end. Nothing
changed = no Athena and no cooldown. If the check fails, a full refresh runs instead and says why. --full skips the check.

Run from the repo root:   dashboard\\.venv\\Scripts\\python.exe dashboard\\sync.py   [--full] [--only payments_daily,dq_results]
Or press "Refresh data from Athena" in the app.
Credentials: on a PC only the named AWS profile (never keys in files or in this code). In the hosted container
(DASHBOARD_HOSTED=1) the default credential chain, i.e. the ECS task role, and never a profile. Nothing is ever
written to AWS except the query result files Athena itself saves in the workgroup's result location.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from lib import hosting  # noqa: E402
from lib.config import Settings, load_settings  # noqa: E402
from lib.schema import DATASETS, conform  # noqa: E402
from lib.sql import check_athena_select  # noqa: E402

QUERIES_DIR = HERE / "queries"
MANIFEST = "manifest.json"
LAKE_SOURCES = HERE / "hosting" / "lake_sources.json"     # dataset -> views + tables -> S3 folders (generated)
CHECK_MAX_PAGES = 5                                        # a plain folder bigger than 5 list pages counts as changed


class SyncError(RuntimeError):
    pass


def dataset_sql(name: str, settings: Settings) -> str:
    """The SELECT for one dataset, with real database names, already safety-checked."""
    spec = DATASETS[name]
    dbs = {f"{k}_db": v for k, v in settings.databases.items()}
    if spec["kind"] == "kpi":
        sql = f"SELECT * FROM {settings.databases['kpi']}.{name}"
    else:
        sql = (QUERIES_DIR / f"{name}.sql").read_text(encoding="utf-8").format(**dbs)
    return check_athena_select(sql, settings.allowed_databases)


def _session(settings: Settings):
    import boto3
    from botocore.exceptions import ProfileNotFound

    if hosting.is_hosted():                      # AWS copy: ECS task role via the default chain, never a profile
        session = boto3.Session(region_name=settings.region)
        if session.get_credentials() is None:
            raise SyncError("no AWS credentials in the container (ECS task role missing?)")
        return session
    try:
        session = boto3.Session(profile_name=settings.profile, region_name=settings.region)
    except ProfileNotFound as e:
        raise SyncError(f"AWS profile '{settings.profile}' not found. Create it once (see README, 'Web dashboard'), "
                        f"or set {settings.profile_env} to the profile name.") from e
    if session.get_credentials() is None:
        raise SyncError(f"AWS profile '{settings.profile}' has no credentials.")
    return session


def _connect(settings: Settings):
    from pyathena import connect
    from pyathena.pandas.cursor import PandasCursor

    return connect(session=_session(settings), region_name=settings.region, work_group=settings.workgroup,
                   schema_name=settings.databases["kpi"], cursor_class=PandasCursor)


def profile_available(settings: Settings) -> bool:
    """True when the named profile exists locally (no AWS call, nothing printed).
    Hosted: True when the default chain finds credentials (the ECS task role; a local endpoint, not an AWS API)."""
    try:
        import boto3
        if hosting.is_hosted():
            return boto3.Session(region_name=settings.region).get_credentials() is not None
        return settings.profile in boto3.Session().available_profiles
    except Exception:
        return False


def credentials_label(settings: Settings) -> str:
    return "default chain (ECS task role)" if hosting.is_hosted() else f"profile={settings.profile}"


def read_manifest(data_dir: Path) -> dict:
    p = data_dir / MANIFEST
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- "anything new?" (no Athena)
class CheckError(RuntimeError):
    pass


def lake_sources() -> dict:
    return json.loads(LAKE_SOURCES.read_text(encoding="utf-8"))


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def check_lake(settings: Settings, session=None) -> dict:
    """The "last changed" marker of every lake table and view the datasets read, WITHOUT Athena:
      Iceberg table  -> its current metadata file (Glue parameter metadata_location: new on every write)
      plain folder   -> one S3 list of its folder: object count, total size, newest change (None if > CHECK_MAX_PAGES)
      view           -> its Glue change time (views.py)
    One glue:GetTables per database + one S3 list per plain folder, run side by side. Raises CheckError."""
    src = lake_sources()
    folders: dict[str, str] = src["tables"]
    views = sorted({v for d in src["datasets"].values() for v in d.get("views", [])})
    layers = sorted({k.split(".", 1)[0] for k in [*folders, *views]})
    if not settings.lake_bucket:
        raise CheckError("no lake bucket configured")
    try:
        session = session or _session(settings)
        glue, s3 = session.client("glue"), session.client("s3")

        def tables_of(layer: str) -> tuple[str, list]:
            db = settings.databases.get(layer) or f"{settings.client}_{layer}_{settings.stage}"
            out, kw = [], {"DatabaseName": db}
            while True:
                r = glue.get_tables(**kw)
                out += r.get("TableList", [])
                if not r.get("NextToken"):
                    return layer, out
                kw["NextToken"] = r["NextToken"]

        def listing(key: str) -> tuple[str, str | None, dt.datetime | None]:
            n = size = pages = 0
            newest = None
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=settings.lake_bucket, Prefix=folders[key]):
                pages += 1
                if pages > CHECK_MAX_PAGES:
                    return key, None, newest                 # too big to check quickly: counted as changed
                for o in page.get("Contents", []):
                    n, size = n + 1, size + int(o.get("Size", 0))
                    newest = o["LastModified"] if newest is None else max(newest, o["LastModified"])
            return key, f"{n} objects, {size} bytes, newest {_iso(newest) if newest else '-'}", newest

        with ThreadPoolExecutor(max_workers=8) as pool:
            catalog = {f"{layer}.{t['Name']}": t for layer, ts in pool.map(tables_of, layers) for t in ts}
            missing = sorted(k for k in [*folders, *views] if k not in catalog)
            if missing:
                raise CheckError(f"not in the Glue catalog: {', '.join(missing)}")
            plain = [k for k in folders if not catalog[k].get("Parameters", {}).get("metadata_location")]
            listed = list(pool.map(listing, plain))
    except CheckError:
        raise
    except Exception as e:                                   # permission, network, throttling…
        raise CheckError(hosting.short(f"{type(e).__name__}: {e}", 160)) from e

    markers, times = {}, []
    for k in folders:
        if k not in plain:
            markers[k] = catalog[k]["Parameters"]["metadata_location"]
            if catalog[k].get("UpdateTime"):
                times.append(catalog[k]["UpdateTime"])
    for k, marker, newest in listed:
        markers[k] = marker
        if newest:
            times.append(newest)
    return {"tables": markers,
            "views": {v: _iso(catalog[v]["UpdateTime"]) if catalog[v].get("UpdateTime") else None for v in views},
            "lake_changed_at": _iso(max(times)) if times else None}


def fingerprint(name: str, settings: Settings, lake: dict, sources: dict | None = None) -> dict:
    """What dataset `name` depends on: its SQL, the markers of its tables and the change times of its views."""
    spec = (sources or lake_sources())["datasets"][name]
    return {"sql": hashlib.sha256(dataset_sql(name, settings).encode()).hexdigest()[:16],
            "tables": {t: lake["tables"].get(t) for t in spec["tables"]},
            "views": {v: lake["views"].get(v) for v in spec.get("views", [])}}


def needs_refresh(name: str, fp: dict, manifest: dict, data_dir: Path) -> bool:
    """Changed tables / views / SQL, a failed or missing dataset, or a folder too big to check."""
    old = manifest.get("datasets", {}).get(name, {})
    return (old.get("status") != "ok" or not (data_dir / f"{name}.parquet").exists()
            or old.get("sources") != fp or None in fp["tables"].values())


def smart_refresh(settings: Settings | None = None, full: bool = False,
                  progress: Callable[[int, int, str, dict], None] | None = None,
                  commit: Callable[[], bool] | None = None) -> dict:
    """Check first, then refresh only what changed. Returns {"action": "up_to_date" | "partial" | "full",
    "check_seconds", "changed", "total", "reason" (set when the check failed: full refresh), "lake_changed_at",
    "manifest"}. Nothing changed: no Athena, and refreshed_at (where the cooldown counts from) stays as it was.
    commit() is asked just before the new files are swapped in (lib/refresher: False = this job was replaced)."""
    settings = settings or load_settings()
    data_dir = settings.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(data_dir)
    t0 = time.time()
    reason, fps, lake = None, None, {}
    try:
        lake = check_lake(settings)
        src = lake_sources()
        fps = {n: fingerprint(n, settings, lake, src) for n in DATASETS}
        changed = [n for n in DATASETS if full or needs_refresh(n, fps[n], manifest, data_dir)]
    except CheckError as e:
        reason, changed = str(e), list(DATASETS)
    out = {"check_seconds": round(time.time() - t0, 1), "changed": changed, "total": len(DATASETS),
           "reason": reason, "lake_changed_at": lake.get("lake_changed_at")}
    if not changed:
        manifest.update(checked_at=_now(), lake_changed_at=lake.get("lake_changed_at"))
        (data_dir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return {**out, "action": "up_to_date", "manifest": manifest}
    extra = {"checked_at": _now(), "lake_changed_at": lake.get("lake_changed_at")} if not reason else {}
    m = run_sync(settings, only=changed, progress=progress, sources=fps, extra=extra, commit=commit)
    return {**out, "action": "partial" if len(changed) < len(DATASETS) else "full", "manifest": m}


def run_sync(settings: Settings | None = None, only: list[str] | None = None,
             progress: Callable[[int, int, str, dict], None] | None = None,
             sources: dict | None = None, extra: dict | None = None,
             commit: Callable[[], bool] | None = None) -> dict:
    """Pull every dataset (or `only`). Returns the manifest. progress(i, n, name, info) is called after each one.
    New files are written next to the old ones and swapped in together at the end, so a viewer never sees half old,
    half new data. `sources` (from smart_refresh) = each dataset's fingerprint, stored when its query succeeds.
    commit() False just before the swap = throw the new files away and change nothing (raises SyncError)."""
    settings = settings or load_settings()
    names = [n for n in DATASETS if not only or n in only]
    unknown = sorted(set(only or []) - set(DATASETS))
    if unknown:
        raise SyncError(f"unknown dataset(s): {unknown}")
    data_dir = settings.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    sqls = {n: dataset_sql(n, settings) for n in names}          # every query checked BEFORE anything runs
    conn = _connect(settings)
    manifest = read_manifest(data_dir) or {"client": settings.client, "datasets": {}}
    manifest.update(client=settings.client, mode="live", workgroup=settings.workgroup)
    total_bytes = 0
    staged: list[tuple[Path, Path]] = []
    token = uuid.uuid4().hex[:8]                               # own temp names: a late, replaced run can't collide
    for i, name in enumerate(names, 1):
        t0 = time.time()
        info = {"status": "ok"}
        tmp = data_dir / f".{name}.{token}.parquet.tmp"
        try:
            cur = conn.cursor()
            cur.execute(sqls[name])
            df = conform(cur.as_pandas(), name)
            df.to_parquet(tmp, index=False)
            staged.append((tmp, data_dir / f"{name}.parquet"))
            scanned = int(cur.data_scanned_in_bytes or 0)
            info.update(rows=len(df), bytes_scanned=scanned, refreshed_at=_now())
            if sources and name in sources:
                info["sources"] = sources[name]
            total_bytes += scanned
        except Exception as e:  # keep going: one broken view must not block the others
            tmp.unlink(missing_ok=True)
            old = manifest.get("datasets", {}).get(name, {})
            info = {**old, "status": "failed", "error": f"{type(e).__name__}: {str(e)[:300]}"}
        info["seconds"] = round(time.time() - t0, 1)
        manifest.setdefault("datasets", {})[name] = info
        if progress:
            progress(i, len(names), name, info)
    if commit is not None and not commit():                    # replaced or marked stalled: keep everything as is
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)
        raise SyncError("this refresh was replaced or stopped: its new files were thrown away")
    for tmp, final in staged:                                  # the swap: all new files at once
        os.replace(tmp, final)
    manifest["refreshed_at"] = _now()
    manifest["last_bytes_scanned"] = total_bytes
    manifest.update(extra or {})
    (data_dir / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def main() -> int:
    ap = argparse.ArgumentParser(description="Refresh dashboard data from Athena (read-only).")
    ap.add_argument("--only", help="comma-separated dataset names (refreshed without the check)")
    ap.add_argument("--full", action="store_true", help="refresh every dataset (skip the 'anything new?' check)")
    a = ap.parse_args()
    settings = load_settings()
    print(f"client={settings.client} workgroup={settings.workgroup} {credentials_label(settings)}", flush=True)

    def show(i, n, name, info):
        extra = f"{info.get('rows', 0):>9,} rows  {_fmt_bytes(info.get('bytes_scanned', 0)):>8}" \
            if info["status"] == "ok" else info.get("error", "")
        print(f"[{i:2}/{n}] {info['status']:6} {name:32} {extra}  {info.get('seconds', '')} s", flush=True)

    try:
        if a.only:
            m = run_sync(settings, only=a.only.split(","), progress=show)
        else:
            r = smart_refresh(settings, full=a.full, progress=show)
            m = r["manifest"]
            if r["reason"]:
                print(f"check failed ({r['reason']}): full refresh instead", flush=True)
            print(f"check: {r['check_seconds']} s, {len(r['changed'])} of {r['total']} dataset(s) to refresh"
                  + (f", last lake change {r['lake_changed_at']} UTC" if r["lake_changed_at"] else ""), flush=True)
            if r["action"] == "up_to_date":
                print("already up to date: nothing refreshed")
                return 0
    except SyncError as e:
        print(f"ERROR: {e}")
        return 1
    failed = [k for k, v in m["datasets"].items() if v.get("status") != "ok"]
    print(f"done: {_fmt_bytes(m['last_bytes_scanned'])} scanned" + (f", FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
