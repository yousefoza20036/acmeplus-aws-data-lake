"""Tests for run_pipeline.py (the helper of .github/workflows/run-pipeline.yml). No AWS.
    python -m pytest .github/scripts -q
"""
import datetime as dt
import json
import pickle
import random

import pytest

import run_pipeline as rp


# ---------------------------------------------------------------- inputs
@pytest.mark.parametrize("client", ["acmeplus", "client-2", "a", "x" * 30])
def test_good_clients(client):
    assert rp.check_inputs(client, "0", "") == (client, 0, None)


@pytest.mark.parametrize("client", ["", "AcmePlus", "acme_plus", "acme plus", "x" * 31, 'a"}', "a;rm -rf /", "é"])
def test_bad_clients(client):
    with pytest.raises(rp.InputError, match="lowercase letters, digits and -"):
        rp.check_inputs(client, "0", "")


@pytest.mark.parametrize("days", ["-1", "1.5", "abc", "91"])
def test_bad_generate_days(days):
    with pytest.raises(rp.InputError, match="generate_days"):
        rp.check_inputs("acmeplus", days, "")


@pytest.mark.parametrize("first", ["0", "-3", "x"])
def test_bad_first_day(first):
    with pytest.raises(rp.InputError, match="first_day"):
        rp.check_inputs("acmeplus", "5", first)


def test_generating_only_for_acmeplus():
    assert rp.check_inputs("acmeplus", "30", "176") == ("acmeplus", 30, 176)
    assert rp.check_inputs("other", "0", "") == ("other", 0, None)            # running the pipeline: any client
    with pytest.raises(rp.InputError, match="only allowed for client acmeplus"):
        rp.check_inputs("other", "1", "")


def test_empty_days_means_zero():
    assert rp.check_inputs(" acmeplus ", "", " ") == ("acmeplus", 0, None)


# ---------------------------------------------------------------- which days
def _checkpoint(tmp_path, day):
    """Same shape as the generator's state.pkl (dates, tuples, random state)."""
    f = tmp_path / "state.pkl"
    f.write_bytes(pickle.dumps({"day": day, "params": {"scale": 1.0}, "random": random.getstate(), "eid": 7,
                                "users": ["U1"], "user_rows": {"U1": ["U1", "2026-01-01"]}, "real_users": ["U1"],
                                "active": {"U1": ("P1", dt.date(2027, 1, 5))}}))
    return str(f)


def test_checkpoint_day(tmp_path):
    assert rp.checkpoint_day(_checkpoint(tmp_path, 175)) == 175
    assert rp.checkpoint_day(str(tmp_path / "missing.pkl")) is None
    assert rp.checkpoint_day("") is None


def test_checkpoint_refuses_code(tmp_path):
    f = tmp_path / "evil.pkl"
    f.write_bytes(pickle.dumps({"day": 1, "x": print}))
    with pytest.raises(pickle.UnpicklingError, match="not allowed"):
        rp.checkpoint_day(str(f))


def test_plan_days():
    assert rp.plan_days(0, None, 175) is None                                 # nothing to generate
    assert rp.plan_days(30, None, 175) == (176, 205)                          # default: checkpoint day + 1
    assert rp.plan_days(1, None, 175) == (176, 176)
    assert rp.plan_days(5, 200, 175) == (200, 204)                            # a later start is fine
    assert rp.plan_days(5, 1, None) == (1, 5)                                 # no checkpoint: first_day needed
    with pytest.raises(rp.InputError, match="give first_day"):
        rp.plan_days(5, None, None)


@pytest.mark.parametrize("first", [1, 170, 175])
def test_already_generated_days_are_blocked(first):
    with pytest.raises(rp.InputError, match="days up to 175 were already generated"):
        rp.plan_days(5, first, 175)


def test_days_label():
    assert rp.days_label("", "") == "none"
    assert rp.days_label("176", "205") == "176–205 (30 days)"
    assert rp.days_label("176", "176") == "176 (1 day)"


# ---------------------------------------------------------------- how the run ended
def _desc(status="SUCCEEDED", output=None, **kw):
    d = {"executionArn": "arn:aws:states:eu-north-1:<account>:execution:dl-pipeline-dev:gh-1-1", "name": "gh-1-1",
         "status": status, "startDate": "2026-12-03T12:00:00.000000+00:00",
         "stopDate": "2026-12-03T12:14:05.500000+00:00"}
    if output is not None:
        d["output"] = json.dumps(output)
    d.update(kw)
    return d


META = {"SdkHttpMetadata": {"HttpStatusCode": 200}, "SdkResponseMetadata": {"RequestId": "r"}}


def test_full_run():
    v = rp.classify(_desc(output=META), "acmeplus")
    assert v["ok"] and v["ended"].startswith("full run")
    assert rp.classify(_desc(output={}), "acmeplus")["ended"].startswith("full run")


def test_paused_fails_the_job():
    out = {"Item": {"pipeline": {"S": "acmeplus"}, "run_id": {"S": "HEALTH"}, "consecutive_failures": {"N": "3"}},
           **META}
    v = rp.classify(_desc(output=out), "acmeplus")
    assert not v["ok"]
    assert v["message"] == "pipeline paused after repeated failures — reset the HEALTH counter (README)"


def test_nothing_to_do_stays_green_with_note():
    v = rp.classify(_desc(output={"Count": 0, "Items": [], "ScannedCount": 0}), "acmeplus")
    assert v["ok"] and v["ended"].startswith("nothing to do") and "still be pending" in v["message"]


def test_lock_held_stays_green_and_says_it_cant_tell():
    out = {"Error": "DynamoDB.ConditionalCheckFailedException", "Cause": "The conditional request failed"}
    v = rp.classify(_desc(output=out), "acmeplus")
    assert v["ok"] and "can't tell these two apart" in v["ended"] and "still be pending" in v["message"]


@pytest.mark.parametrize("output", [None, ["a"], {"Something": "else"}])
def test_unknown_output_is_not_guessed(output):
    d = _desc(output=output) if output is not None else _desc()
    v = rp.classify(d, "acmeplus")
    assert v["ok"] and v["ended"].startswith("unknown")


def test_no_config_for_client():
    cause = ("An error occurred while executing the state 'LoadSettings' (entered at the event id #4). The JSONata "
             "expression '$states.result.Item.bucket.S' specified for the field 'Assign/bucket' returned nothing.")
    v = rp.classify(_desc("FAILED", error="States.QueryEvaluationError", cause=cause), "newclient")
    assert not v["ok"]
    assert v["message"] == "no config for client newclient — add it to config/ and run seed.py first"


def test_other_failures_show_the_error():
    v = rp.classify(_desc("FAILED", error="PipelineFailed", cause='{"Error":"Glue.X"}'), "acmeplus")
    assert not v["ok"] and v["message"] == "pipeline failed: PipelineFailed" and "Glue.X" in v["details"]
    v = rp.classify(_desc("FAILED", error="States.QueryEvaluationError", cause="state 'Gold' ..."), "acmeplus")
    assert v["message"].startswith("pipeline failed")                        # not "no config": a later state


@pytest.mark.parametrize("status", ["TIMED_OUT", "ABORTED"])
def test_timeout_and_abort_fail(status):
    assert not rp.classify(_desc(status), "acmeplus")["ok"]


def test_duration():
    assert rp.duration(_desc()) == "14m 05s"
    assert rp.duration(_desc(stopDate="2026-12-03T13:30:09+00:00")) == "1h 30m 09s"
    assert rp.duration({"startDate": "x"}) == "?"


# ---------------------------------------------------------------- summary + CLI
def test_summary_rows():
    ok, text, msg = rp.summary(_desc(output=META), "acmeplus", "176–205 (30 days)", "eu-north-1")
    assert ok
    for part in ("| Client | `acmeplus` |", "| Days loaded | 176–205 (30 days) |", "gh-1-1", "**SUCCEEDED**",
                 "| Duration | 14m 05s |", "console.aws.amazon.com/states"):
        assert part in text


def test_summary_without_result():
    ok, text, msg = rp.summary(None, "acmeplus", "none", "eu-north-1")
    assert not ok and msg == "no pipeline run was started"
    ok, text, msg = rp.summary(None, "acmeplus", "none", "eu-north-1", "arn:aws:states:r:a:execution:sm:gh-9-1")
    assert not ok and "gh-9-1" in text and "result was not read" in msg


def test_cli_days_and_result(tmp_path, monkeypatch, capsys):
    out, summ = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summ))
    monkeypatch.setenv("CLIENT", "acmeplus")
    monkeypatch.setenv("GENERATE_DAYS", "3")
    monkeypatch.setenv("FIRST_DAY", "")
    assert rp.main(["x", "days", _checkpoint(tmp_path, 10)]) == 0
    assert out.read_text() == "first=11\nlast=13\n"

    paused = {"Item": {"run_id": {"S": "HEALTH"}}}
    f = tmp_path / "execution.json"
    f.write_text(json.dumps(_desc(output=paused)))
    monkeypatch.setenv("FIRST", "11")
    monkeypatch.setenv("LAST", "13")
    assert rp.main(["x", "result", str(f)]) == 1
    assert "11–13 (3 days)" in summ.read_text(encoding="utf-8")
    assert "::error::pipeline paused after repeated failures" in capsys.readouterr().out


def test_cli_check_errors_are_annotations(monkeypatch, capsys):
    monkeypatch.setenv("CLIENT", "other")
    monkeypatch.setenv("GENERATE_DAYS", "5")
    assert rp.main(["x", "check"]) == 1
    assert capsys.readouterr().out.startswith("::error::generate_days > 0 is only allowed")
