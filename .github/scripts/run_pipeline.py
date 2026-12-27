"""Helper for .github/workflows/run-pipeline.yml (stdlib only, no AWS calls: the workflow does those with the CLI).

    python3 .github/scripts/run_pipeline.py check                      inputs from env CLIENT, GENERATE_DAYS, FIRST_DAY
    python3 .github/scripts/run_pipeline.py days CHECKPOINT_FILE        -> first=/last= lines (empty when no data)
    python3 .github/scripts/run_pipeline.py result DESCRIBE_JSON         -> job summary (Markdown); exit 1 unless OK

Tests: .github/scripts/test_run_pipeline.py (run by pr.yml).
"""
import datetime as dt
import json
import os
import pickle
import re
import sys

GENERATOR_CLIENT = "acmeplus"       # generate_acmeplus_v1_5.py only makes Acme Plus data
MAX_DAYS = 90
PENDING_NOTE = "Files may still be pending: run again with `generate_days=0`."
PAUSED = "pipeline paused after repeated failures — reset the HEALTH counter (README)"
DELETE_ITEM_KEYS = {"SdkHttpMetadata", "SdkResponseMetadata", "Attributes", "ConsumedCapacity", "ItemCollectionMetrics"}


class InputError(ValueError):
    pass


# ---------------------------------------------------------------- 1) inputs
def check_inputs(client: str, generate_days: str, first_day: str) -> tuple[str, int, int | None]:
    client, generate_days, first_day = client.strip(), generate_days.strip() or "0", first_day.strip()
    if not re.fullmatch(r"[a-z0-9-]{1,30}", client):
        raise InputError(f"client '{client}': only lowercase letters, digits and -, at most 30 characters")
    if not re.fullmatch(r"\d+", generate_days) or int(generate_days) > MAX_DAYS:
        raise InputError(f"generate_days '{generate_days}': a whole number from 0 to {MAX_DAYS}")
    if first_day and (not re.fullmatch(r"\d+", first_day) or int(first_day) < 1):
        raise InputError(f"first_day '{first_day}': a whole number, 1 or more (or empty)")
    days = int(generate_days)
    if days and client != GENERATOR_CLIENT:
        raise InputError(f"generate_days > 0 is only allowed for client {GENERATOR_CLIENT} "
                         f"(the generator makes {GENERATOR_CLIENT} data only); use generate_days=0 for {client}")
    return client, days, int(first_day) if first_day else None


# ---------------------------------------------------------------- 2) which days to generate
class _CheckpointUnpickler(pickle.Unpickler):
    """The checkpoint holds plain data (lists, dicts, tuples, dates): refuse anything else."""
    ALLOWED = {("datetime", "date"), ("datetime", "datetime"), ("datetime", "timedelta"), ("datetime", "timezone"),
               ("builtins", "set"), ("builtins", "frozenset")}

    def find_class(self, module, name):
        if (module, name) in self.ALLOWED:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"not allowed in a checkpoint: {module}.{name}")


def checkpoint_day(path: str) -> int | None:
    """Last generated day from the generator's checkpoint (pipeline/generator/state.pkl), None when there is none."""
    if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
        return None
    with open(path, "rb") as f:
        ck = _CheckpointUnpickler(f).load()
    return int(ck["day"])


def plan_days(days: int, first_day: int | None, ck_day: int | None) -> tuple[int, int] | None:
    if not days:
        return None
    if first_day is None:
        if ck_day is None:
            raise InputError("no generator checkpoint in S3 yet: give first_day (e.g. -f first_day=1)")
        first_day = ck_day + 1
    if ck_day is not None and first_day <= ck_day:
        raise InputError(f"days up to {ck_day} were already generated (checkpoint): first_day must be "
                         f"{ck_day + 1} or more, or leave it empty")
    return first_day, first_day + days - 1


def days_label(first: str, last: str) -> str:
    if not first:
        return "none"
    n = int(last) - int(first) + 1
    return f"{first}–{last} ({n} days)" if n > 1 else f"{first} (1 day)"


# ---------------------------------------------------------------- 3) how did the run end?
def classify(desc: dict, client: str) -> dict:
    """desc = `aws stepfunctions describe-execution` JSON. The 3 early endings of dl-pipeline are Succeed states too,
    so the OUTPUT tells them apart (JSONata: a Succeed state returns its input):
      PausedAfterFailures <- CheckHealth's getItem result  -> {"Item": {"run_id": {"S": "HEALTH"}, ...}}
      NothingToDo         <- ListPendingFiles' query result -> {"Count": .., "Items": [..]}
      AlreadyRunning      <- AcquireLock's error (Catch)     -> {"Error": "DynamoDB.ConditionalCheckFailedException"}
      Done                <- ReleaseLock's deleteItem result -> {} or SDK metadata only
    BUT Done is also reached through ReleaseLock's Catch with the same error as AlreadyRunning (a full run whose
    expired lock was taken over): those two can't be told apart, and the summary says so."""
    status = desc.get("status", "?")
    if status == "SUCCEEDED":
        try:
            out = json.loads(desc.get("output") or "null")
        except ValueError:
            out = None
        if isinstance(out, dict):
            if (out.get("Item") or {}).get("run_id", {}).get("S") == "HEALTH":
                return {"ok": False, "ended": "paused (circuit breaker)", "message": PAUSED}
            if "Items" in out and "Count" in out:
                return {"ok": True, "ended": "nothing to do: fewer pending files than `min_pending_files`",
                        "message": PENDING_NOTE}
            if out.get("Error") == "DynamoDB.ConditionalCheckFailedException":
                return {"ok": True, "ended": "lock held: another run holds the lock, OR a full run whose expired lock "
                        "was taken over at the end (the output can't tell these two apart)", "message": PENDING_NOTE}
            if set(out) <= DELETE_ITEM_KEYS:
                return {"ok": True, "ended": "full run: crawlers, silver, gold and data quality done, lock released",
                        "message": "If more files than `max_files_per_run` were waiting, the rest is still pending: "
                                   "run again with `generate_days=0`."}
        return {"ok": True, "ended": "unknown: the output doesn't show which end state was reached",
                "message": PENDING_NOTE}
    if status == "FAILED":
        error, cause = desc.get("error") or "", desc.get("cause") or ""
        if error == "States.QueryEvaluationError" and re.search(r"'(LoadSettings|ListPendingFiles)'", cause):
            return {"ok": False, "ended": "failed at the start (no settings)",
                    "message": f"no config for client {client} — add it to config/ and run seed.py first",
                    "details": f"{error}: {cause[:500]}"}
        return {"ok": False, "ended": "failed", "message": f"pipeline failed: {error or '?'}",
                "details": cause[:1500]}
    return {"ok": False, "ended": status.lower().replace("_", " "), "message": f"the run ended {status}"}


def duration(desc: dict) -> str:
    try:
        start = dt.datetime.fromisoformat(desc["startDate"])
        stop = dt.datetime.fromisoformat(desc["stopDate"])
    except (KeyError, TypeError, ValueError):
        return "?"
    s = int((stop - start).total_seconds())
    return f"{s // 3600}h {s % 3600 // 60:02d}m {s % 60:02d}s" if s >= 3600 else f"{s // 60}m {s % 60:02d}s"


def summary(desc: dict | None, client: str, days: str, region: str, started_arn: str = "") -> tuple[bool, str, str]:
    """(ok, Markdown for the job summary, one-line message)."""
    rows = [("Client", f"`{client}`"), ("Days loaded", days)]
    if desc is None and started_arn:
        rows.append(("Execution", f"`{started_arn.rsplit(':', 1)[-1]}`"))
        verdict = {"ok": False, "message": "the pipeline was started but its result was not read (the job stopped "
                                           "while waiting): check the run in the Step Functions console"}
    elif desc is None:
        rows.append(("Pipeline run", "not started (an earlier step failed)"))
        verdict = {"ok": False, "message": "no pipeline run was started"}
    else:
        verdict = classify(desc, client)
        arn = desc.get("executionArn", "")
        link = f"https://{region}.console.aws.amazon.com/states/home?region={region}#/v2/executions/details/{arn}"
        rows += [("Execution", f"[`{desc.get('name', '?')}`]({link})"), ("Status", f"**{desc.get('status', '?')}**"),
                 ("Ended", verdict["ended"]), ("Duration", duration(desc))]
    lines = ["### Run the pipeline", "", "| | |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows] + [""]
    lines.append(("" if verdict["ok"] else "❌ ") + verdict["message"])
    if verdict.get("details"):
        lines += ["", "```", verdict["details"].replace("```", "'''"), "```"]
    return verdict["ok"], "\n".join(lines) + "\n", verdict["message"]


# ---------------------------------------------------------------- CLI
def _append(path: str | None, text: str) -> None:
    """$GITHUB_OUTPUT / $GITHUB_STEP_SUMMARY (stdout stays free for the log and the ::error:: annotations)."""
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    env = os.environ.get
    try:
        if cmd == "check":
            client, days, first = check_inputs(env("CLIENT", ""), env("GENERATE_DAYS", "0"), env("FIRST_DAY", ""))
            if not days and first is not None:
                print("::warning::first_day is ignored when generate_days = 0")
            print(f"inputs OK: client={client} generate_days={days} first_day={first or '(from checkpoint)'}")
            return 0
        if cmd == "days":
            _, days, first = check_inputs(env("CLIENT", ""), env("GENERATE_DAYS", "0"), env("FIRST_DAY", ""))
            ck = checkpoint_day(argv[2] if len(argv) > 2 else "")
            print(f"checkpoint: {'none' if ck is None else f'last generated day {ck}'}", file=sys.stderr)
            span = plan_days(days, first, ck)
            out = f"first={span[0] if span else ''}\nlast={span[1] if span else ''}\n"
            print(out, end="")
            _append(env("GITHUB_OUTPUT"), out)
            return 0
        if cmd == "result":
            path = argv[2] if len(argv) > 2 else ""
            desc = None
            if path and os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    desc = json.load(f)
            ok, text, message = summary(desc, env("CLIENT", "?"), days_label(env("FIRST", ""), env("LAST", "")),
                                        env("AWS_REGION", "eu-north-1"), env("EXECUTION_ARN", ""))
            print(text)
            _append(env("GITHUB_STEP_SUMMARY"), text)
            print(f"::notice::{message}" if ok else f"::error::{message}")
            return 0 if ok else 1
    except InputError as e:
        print(f"::error::{e}")
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
