#!/usr/bin/env python3
"""
Acme Plus - fake digital-subscription data generator (100% fake, safe to use).

Makes ~1 GB of "raw" bronze data with real-world problems on purpose,
then uploads it to your S3 bucket in batches (so CloudShell disk never fills).

Usage (in AWS CloudShell):
    python3 generate_acmeplus.py --bucket YOUR-BUCKET-NAME
Options:
    --days 90          number of days to generate (default 90)
    --scale 1.0        0.1 = ~100 MB test run, 1.0 = ~1 GB
    --local-only DIR   write files to a local folder, do not upload
    --s3-prefix P      v1.2: upload under s3://BUCKET/P/ (e.g. landing, for the gatekeeper)
    --add-day N        v1.1: replay days 1..N-1 silently (same seed, same story) and
                       write/upload ONLY day N, e.g. --add-day 91 -> dt=2026-09-29.
                       plans/users are not rewritten. Keep --days 90 (users depend on it).
    --add-days A-B     v1.4: like --add-day, but replays days 1..A-1 ONCE and writes days A..B
                       (each day in its own dt= folder). Use with --local-only DIR, then upload day by day.
    --no-checkpoint    v1.5: ignore / do not write the checkpoint (always replay from day 1)
  v1.5 CHECKPOINT: every --add-day(s) run saves the simulation state after its last day to
                       ~/.acmeplus_checkpoint/state.pkl (+ a copy in S3 when --bucket is given).
                       The next --add-day(s) run starts from there instead of replaying days 1..N-1:
                       same output, seconds instead of minutes. First run after v1.4 still replays once.
                       With --s3-prefix landing, add mode uploads every 5 days (CloudShell disk stays small).
    --users-from-day N v1.3: from day N on, each added day also writes a USERS DELTA
                       bronze/users/dt=<day>/users.csv = new signups (~800) + changed users (~50).
                       Default 95 (days 91-94 were loaded without users). Days before N replay
                       exactly as in v1.2 (separate random generator for the delta).
"""
import argparse, csv, json, os, pickle, random, shutil, subprocess, sys
from datetime import date, datetime, timedelta, timezone

p = argparse.ArgumentParser()
p.add_argument("--bucket")
p.add_argument("--days", type=int, default=90)
p.add_argument("--scale", type=float, default=1.0)
p.add_argument("--local-only")
p.add_argument("--add-day", type=int)                  # v1.1
p.add_argument("--add-days")                           # v1.4: e.g. 96-125
p.add_argument("--s3-prefix", default="")              # v1.2: e.g. landing -> s3://bucket/landing/bronze/...
p.add_argument("--users-from-day", type=int, default=95) # v1.3
p.add_argument("--no-checkpoint", action="store_true")  # v1.5
a = p.parse_args()
if not a.bucket and not a.local_only:
    sys.exit("Give --bucket YOUR-BUCKET-NAME (or --local-only DIR)")

random.seed(42)
START = date(2026, 7, 1)
WORK = a.local_only or "/tmp/acmeplus_gen"
UPLOAD = not a.local_only
S = a.scale

N_USERS = int(300_000 * S)
INITIAL_ACTIVE = int(60_000 * S)
NEW_SUBS_PER_DAY = int(2_500 * S)
USAGE_PER_DAY = int(50_000 * S)
CANCEL_RATE = 0.003          # share of active subs that cancel per day
PAY_FAIL_RATE = 0.05
SMALL_FILES_DAY = date(2026, 8, 15)   # this day is split into 500 tiny files
PROMO_FROM_DAY = 61                   # schema evolution: new JSON field
FEE_FROM_DAY = 75                     # schema evolution: new CSV column
NEW_SIGNUPS_PER_DAY = int(800 * S)    # v1.3: brand-new users per added day
CHANGED_USERS_PER_DAY = int(50 * S)   # v1.3: existing users who change country / opt-in
SIGNUP_SUBSCRIBE_RATE = 0.30          # v1.3: share of new signups who subscribe the same day

PLANS = [  # plan_id, name, price_usd, period_days
    ("P1", "Basic Monthly", 4.99, 30),
    ("P2", "Standard Monthly", 9.99, 30),
    ("P3", "Premium Monthly", 14.99, 30),
    ("P4", "Basic Yearly", 49.99, 365),
    ("P5", "Standard Yearly", 99.99, 365),
    ("P6", "Premium Yearly", 149.99, 365),
]
PLAN = {p[0]: p for p in PLANS}
COUNTRIES = ["EG", "SA", "AE", "NG", "KE", "ZA", "MA", "DE", "FR", "GB", "IN", "US"]
DEVICES = ["android", "ios", "web", "smart_tv"]
ACTIONS = ["app_open", "play", "pause", "search", "download", "share", "logout"]
METHODS = ["card", "wallet", "carrier_billing"]
STATUS_SPELLINGS = ["SUCCESS"] * 8 + ["success", "Success"]   # messy casing on purpose

def upload_and_clean():
    if not UPLOAD or not os.path.isdir(WORK):            # v1.5: nothing left to upload (last batch already sent)
        return
    dest = "s3://%s/%s" % (a.bucket, (a.s3_prefix.strip("/") + "/") if a.s3_prefix else "")   # v1.2
    print("  uploading batch to %s ..." % dest, flush=True)
    subprocess.run(["aws", "s3", "cp", WORK, dest,
                    "--recursive", "--only-show-errors"], check=True)
    shutil.rmtree(WORK, ignore_errors=True)

ADD = a.add_day                                          # v1.1: None = normal full run
ADD_FROM, ADD_TO = (ADD, ADD) if ADD else (None, None)
if a.add_days:                                           # v1.4: a range of new days
    ADD_FROM, ADD_TO = (int(x) for x in a.add_days.split("-"))
    ADD = ADD_FROM                                       # "add mode": plans/users are not rewritten
if ADD is not None and ADD <= a.days:
    sys.exit("--add-day(s) must be after the existing days (e.g. 91 when --days 90)")
if ADD_FROM is not None and ADD_TO < ADD_FROM:
    sys.exit("--add-days A-B needs B >= A")
LAST_DAY = ADD_TO if ADD else a.days

# ---------- v1.5: checkpoint (state after the last generated day) ----------
CK_DIR = os.path.expanduser("~/.acmeplus_checkpoint")
CK_FILE = os.path.join(CK_DIR, "state.pkl")
CK_S3 = "s3://%s/pipeline/generator/state.pkl" % a.bucket if a.bucket else None
CK_PARAMS = {"scale": S, "days": a.days, "users_from_day": a.users_from_day, "version": "1.5"}
ck = None
if ADD is not None and not a.no_checkpoint:
    if not os.path.exists(CK_FILE) and CK_S3:
        r = subprocess.run(["aws", "s3", "cp", CK_S3, CK_FILE, "--only-show-errors"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # first run: no copy in S3 yet
        print("checkpoint copied from S3" if r.returncode == 0 else "no checkpoint yet: replaying once from day 1", flush=True)
    if os.path.exists(CK_FILE):
        with open(CK_FILE, "rb") as f:
            ck = pickle.load(f)
        if ck["params"] != CK_PARAMS or ck["day"] >= ADD_FROM:
            print("checkpoint day %d not usable for day %d (or other settings): replaying from day 1"
                  % (ck["day"], ADD_FROM), flush=True)
            ck = None
        else:
            print("checkpoint found: resuming after day %d (no replay of days 1..%d)" % (ck["day"], ck["day"]), flush=True)

def path(*parts):
    f = os.path.join(WORK, *parts)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    return f

def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

def rand_time(d):
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(seconds=random.randint(0, 86399))

eid = 0
def next_id(prefix):
    global eid
    eid += 1
    return "%s%010d" % (prefix, eid)

# ---------- reference data: plans + users ----------
shutil.rmtree(WORK, ignore_errors=True)
with open(path("bronze", "plans", "plans.csv") if not ADD else os.devnull, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["plan_id", "plan_name", "price", "currency", "billing_period_days"])
    for pid, name, price, days in PLANS:
        w.writerow([pid, name, price, "USD", days])

if ck is not None:                                       # v1.5: restore instead of rebuilding
    random.setstate(ck["random"]); eid = ck["eid"]
    users, user_rows, real_users, active = ck["users"], ck["user_rows"], ck["real_users"], ck["active"]
users = users if ck is not None else []
for i in (range(1, N_USERS + 1) if ck is None else []):
    uid = ("TEST%06d" % i) if random.random() < 0.002 else ("U%07d" % i)   # test users to filter out
    users.append(uid)
user_rows = user_rows if ck is not None else {}                              # v1.3: uid -> row (for changes)
users_file = open(path("bronze", "users", "dt=%s" % START.isoformat(), "users.csv")   # v1.3: dt= folder
                  if not ADD else os.devnull, "w", newline="")                             # v1.1
uw = csv.writer(users_file)
uw.writerow(["user_id", "signup_date", "country", "device", "email", "marketing_opt_in"])
for uid in (users if ck is None else []):
    signup = START - timedelta(days=random.randint(-a.days, 700))
    country = "" if random.random() < 0.01 else random.choice(COUNTRIES)          # missing country
    opt = random.choice(["true", "false", "yes", "no", "1", "0"])                 # messy booleans
    row = [uid, signup.isoformat(), country, random.choice(DEVICES), "%s@example.com" % uid.lower(), opt]
    uw.writerow(row)
    user_rows[uid] = row                                                         # v1.3
    if random.random() < 0.005:
        uw.writerow(row)                                                         # duplicate user rows
users_file.close()
print("users + plans written", flush=True)

# ---------- simulation state ----------
if ck is None:
    real_users = [u for u in users if u.startswith("U")]
    active = {}   # user_id -> (plan_id, next_renewal_date)
    for uid in random.sample(real_users, min(INITIAL_ACTIVE, len(real_users))):
        pid = random.choice(PLANS)[0]
        active[uid] = (pid, START + timedelta(days=random.randint(0, PLAN[pid][3] - 1)))

def write_jsonl(rows, folder, d, n_files):
    chunks = [rows[i::n_files] for i in range(n_files)]
    for k, chunk in enumerate(chunks):
        with open(path("bronze", folder, "dt=%s" % d.isoformat(), "part-%04d.json" % k), "w") as f:
            for r in chunk:
                f.write(json.dumps(r) + "\n")

for day_no in range((ck["day"] + 1) if ck else 1, LAST_DAY + 1):
    d = START + timedelta(days=day_no - 1)
    sub_events, payments = [], []

    def pay(uid, ev_id, amount, ts):
        status = "FAILED" if random.random() < PAY_FAIL_RATE else random.choice(STATUS_SPELLINGS)
        row = {"payment_id": next_id("PAY"), "user_id": uid, "event_id": ev_id,
               "amount": amount, "currency": "USD", "status": status,
               "method": random.choice(METHODS), "paid_ts": iso(ts)}
        if day_no >= FEE_FROM_DAY:
            row["fee"] = round(amount * 0.03, 2)
        payments.append(row)
        return status

    def event(uid, etype, pid, ts, amount=None, reason=None):
        e = {"event_id": next_id("EV"), "user_id": uid, "plan_id": pid, "event_type": etype,
             "event_ts": iso(ts), "amount": amount, "source": random.choice(DEVICES)}
        if reason:
            e["reason"] = reason
        if amount is not None and random.random() < 0.02:
            e["amount"] = "%.2f" % amount                   # number sometimes sent as text
        if day_no >= PROMO_FROM_DAY:
            e["promo_code"] = random.choice([None, None, None, "SUMMER26", "WELCOME"])
        if random.random() < 0.003:
            e["plan_id"] = None                             # broken record
        sub_events.append(e)
        return e["event_id"]

    # renewals due today
    for uid, (pid, ren) in list(active.items()):
        if ren == d:
            ts = rand_time(d); price = PLAN[pid][2]
            ev = event(uid, "renew", pid, ts, price)
            if pay(uid, ev, price, ts) == "FAILED":
                event(uid, "cancel", pid, ts + timedelta(hours=1), reason="payment_failed")
                del active[uid]
            else:
                active[uid] = (pid, d + timedelta(days=PLAN[pid][3]))
    # voluntary cancels and plan changes
    for uid in random.sample(list(active.keys()), int(len(active) * CANCEL_RATE)):
        pid = active[uid][0]
        event(uid, "cancel", pid, rand_time(d), reason=random.choice(["too_expensive", "not_using", "other"]))
        del active[uid]
    for uid in random.sample(list(active.keys()), int(len(active) * 0.001)):
        old, ren = active[uid]
        new = random.choice([p[0] for p in PLANS if p[0] != old])
        event(uid, "upgrade" if PLAN[new][2] > PLAN[old][2] else "downgrade", new, rand_time(d))
        active[uid] = (new, ren)
    # v1.3: users delta (own random generator, so earlier days replay exactly as before)
    user_delta = []
    if ADD is not None and day_no >= a.users_from_day:
        urng = random.Random(1000 + day_no)
        first = N_USERS + (day_no - a.users_from_day) * NEW_SIGNUPS_PER_DAY + 1
        new_ids = ["U%07d" % i for i in range(first, first + NEW_SIGNUPS_PER_DAY)]
        for uid in new_ids:
            row = [uid, d.isoformat(), urng.choice(COUNTRIES), urng.choice(DEVICES),
                   "%s@example.com" % uid.lower(), urng.choice(["true", "false", "yes", "no", "1", "0"])]
            user_rows[uid] = row
            user_delta.append(row)
        for uid in urng.sample([u for u in user_rows if u.startswith("U") and u not in new_ids],
                               CHANGED_USERS_PER_DAY):
            row = list(user_rows[uid])
            row[2] = urng.choice([c for c in COUNTRIES if c != row[2]])          # moved country
            row[5] = urng.choice(["true", "false"])                              # new opt-in choice
            user_rows[uid] = row
            user_delta.append(row)
        real_users.extend(new_ids)                                               # they can subscribe from now on
        for uid in new_ids:
            if urng.random() < SIGNUP_SUBSCRIBE_RATE and uid not in active:
                pid = random.choices(PLANS, weights=[30, 30, 15, 10, 10, 5])[0][0]
                ts = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + \
                     timedelta(seconds=urng.randint(0, 86399))
                price = PLAN[pid][2]
                ev = event(uid, "subscribe", pid, ts, price)
                if pay(uid, ev, price, ts) != "FAILED":
                    active[uid] = (pid, d + timedelta(days=PLAN[pid][3]))
    # new subscriptions
    free = [u for u in random.sample(real_users, NEW_SUBS_PER_DAY * 2) if u not in active][:NEW_SUBS_PER_DAY]
    for uid in free:
        pid = random.choices(PLANS, weights=[30, 30, 15, 10, 10, 5])[0][0]
        ts = rand_time(d); price = PLAN[pid][2]
        ev = event(uid, "subscribe", pid, ts, price)
        if pay(uid, ev, price, ts) != "FAILED":
            active[uid] = (pid, d + timedelta(days=PLAN[pid][3]))
    # a few refunds (negative amounts are legit here)
    for row in random.sample(payments, max(1, len(payments) // 500)):
        payments.append(dict(row, payment_id=next_id("PAY"), amount=-row["amount"], status="REFUNDED"))
    # duplicates on purpose
    sub_events += random.sample(sub_events, len(sub_events) // 200)

    # usage events (the big one)
    usage = []
    pool = list(active.keys()) or real_users
    for _ in range(USAGE_PER_DAY):
        uid = random.choice(pool)
        ts = rand_time(d)
        if random.random() < 0.01:
            ts -= timedelta(days=random.randint(1, 3))      # late-arriving events
        u = {"usage_id": next_id("US"), "user_id": None if random.random() < 0.003 else uid,
             "action": random.choice(ACTIONS), "content_id": "C%05d" % random.randint(1, 20000),
             "watch_seconds": random.randint(0, 3600), "device": random.choice(DEVICES),
             "app_version": random.choice(["3.2.0", "3.2.1", "3.3.0", "1.0.9"]), "event_ts": iso(ts)}
        if u["app_version"] == "1.0.9":
            u["event_ts"] = int(ts.timestamp() * 1000)      # old app sends epoch millis (mixed type)
        usage.append(u)
    usage += random.sample(usage, len(usage) // 100)        # 1% duplicates

    write_today = (ADD is None) or (ADD_FROM <= day_no <= ADD_TO)        # v1.1/v1.4: replay silently
    if write_today:
        write_jsonl(sub_events, "subscription_events", d, 2)
        write_jsonl(usage, "usage_events", d, 500 if d == SMALL_FILES_DAY else 8)
        cols = ["payment_id", "user_id", "event_id", "amount", "currency", "status", "method", "paid_ts"]
        if day_no >= FEE_FROM_DAY:
            cols.append("fee")
        with open(path("bronze", "payments", "dt=%s" % d.isoformat(), "payments.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(payments)
        if user_delta:                                                           # v1.3
            with open(path("bronze", "users", "dt=%s" % d.isoformat(), "users.csv"), "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["user_id", "signup_date", "country", "device", "email", "marketing_opt_in"])
                w.writerows(user_delta)

    print("day %3d %s  sub_events=%d payments=%d usage=%d active=%d users_delta=%d" %
          (day_no, d, len(sub_events), len(payments), len(usage), len(active), len(user_delta)), flush=True)
    if day_no % 10 == 0 and ADD is None:
        upload_and_clean()
    if ADD is not None and write_today and (day_no - ADD_FROM) % 5 == 4:   # v1.5: upload every 5 added days
        upload_and_clean()

upload_and_clean()
if ADD is not None and not a.no_checkpoint:                                     # v1.5: save state after LAST_DAY
    os.makedirs(CK_DIR, exist_ok=True)
    with open(CK_FILE, "wb") as f:
        pickle.dump({"day": LAST_DAY, "params": CK_PARAMS, "random": random.getstate(), "eid": eid,
                     "users": users, "user_rows": user_rows, "real_users": real_users, "active": active}, f)
    print("checkpoint saved: state after day %d -> %s" % (LAST_DAY, CK_FILE), flush=True)
    if CK_S3:
        subprocess.run(["aws", "s3", "cp", CK_FILE, CK_S3, "--only-show-errors"], check=False)
print("DONE")
