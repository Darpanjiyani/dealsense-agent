#!/usr/bin/env python3
"""Run the whole pipeline on the saved fixture without touching real state.
The daily run calls this first; if it fails, the code is broken, so send the failure alert, not a digest.
Usage: python3 scripts/selftest.py
"""
import copy
import datetime as dt
import json
import pathlib
import subprocess
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from card_matrix import matrix  # noqa: E402
from deals import merge, validate  # noqa: E402
from ledger import plan  # noqa: E402
from render_digest import build  # noqa: E402

fail = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fail.append(name)


r = subprocess.run([sys.executable, str(HERE / "validate_config.py")], capture_output=True, text=True)
check("config valid", r.returncode == 0)

fx = json.loads((ROOT / "tests/fixtures/example_extracted.json").read_text())["deals"]
check("fixture valid", not [e for i, d in enumerate(fx) for e in validate(d, i)])
check("merge collapses duplicate promo", len(merge(fx)) == len(fx) - 1)

prefs = yaml.safe_load((ROOT / "config/preferences.yaml").read_text())
settings = yaml.safe_load((ROOT / "config/settings.yaml").read_text())
state = {"deals": {}}
d0 = dt.date(2026, 12, 2)
p1 = plan(copy.deepcopy(fx), d0, prefs, state)
check("day 1 finds new deals", len(p1["new"]) >= 5 and p1["best_pick"] is not None)
check("best pick is the PayPal $10 (Uber Eats fit)", p1["best_pick"]["merchant"].startswith("Any store"))
p2 = plan(copy.deepcopy(fx), d0 + dt.timedelta(days=1), prefs, state)
check("day 2 same emails -> nothing new", len(p2["new"]) == 0 and len(p2["expiring"]) == 0)
p3 = plan([], d0 + dt.timedelta(days=2), prefs, state)
check("day 3 -> exactly one expiry reminder (Pay in 4)", len(p3["expiring"]) == 1)
p4 = plan([], d0 + dt.timedelta(days=3), prefs, state)
check("day 4 -> reminder not repeated", len(p4["expiring"]) == 0)

# Repeat rounds: the same offer re-sent while still running stays quiet, but once its end date
# has passed and it comes back with a new window, it is shown again ("Back again").
dated = [d for d in merge(copy.deepcopy(fx)) if d.get("expires") and d["kind"] == "deal"]
last = max(dated, key=lambda d: d["expires"])
last_end = dt.date.fromisoformat(last["expires"])
resent = [dict(copy.deepcopy(last), expires=(last_end + dt.timedelta(days=10)).isoformat())]
p5 = plan(copy.deepcopy(resent), last_end - dt.timedelta(days=5), prefs, state)
check("extended while still running -> not shown again", not p5["new"] and not p5["expiring"])
back = [dict(copy.deepcopy(last), expires=(last_end + dt.timedelta(days=40)).isoformat())]
p6 = plan(copy.deepcopy(back), last_end + dt.timedelta(days=15), prefs, state)
check("back after it ended -> shown again as a new round",
      len(p6["new"]) == 1 and p6["new"][0].get("repeat", {}).get("round") == 2)
p7 = plan(copy.deepcopy(back), last_end + dt.timedelta(days=16), prefs, state)
check("new round not repeated next day", not p7["new"] and not p7["expiring"])
p8 = plan([], last_end + dt.timedelta(days=38), prefs, state)
check("new round gets its own expiry reminder", len(p8["expiring"]) == 1)
_, html_back, _ = build(p6, matrix(d0), settings, {"emails": 1, "web": 0}, test=True)
check("repeat shows 'Back again' tag", "Back again" in html_back)

m = matrix(d0)
check("card table has rows", len(m["rows"]) >= 10)
subj, html_doc, text = build(p1, m, settings, {"emails": 13, "web": 0}, test=True)
check("digest renders", "Best pick today" in html_doc and "WHICH CARD TO USE" in text and subj)
check("digest is slim (< 12k chars)", len(html_doc) < 12000)
check("no long digit strings in digest", not any(c.isdigit() and len(c) >= 12 for c in html_doc.split()))

# --- Uber source (added 2026-12-09)
sys.path.insert(0, str(HERE))
from gmail_query import build_query  # noqa: E402
senders = yaml.safe_load((ROOT / "config/senders.yaml").read_text())
q = build_query(senders, 3)
check("Uber promo senders are searched", "from:uber@uber.com" in q and "from:noreply@uber.com" in q)
check("Uber job-application sender is excluded", "-from:talent@uber.com" in q and "from:uber.com " not in q)
ux = json.loads((ROOT / "tests/fixtures/uber_example.json").read_text())["deals"]
check("Uber fixture valid", not [e for i, d in enumerate(ux) for e in validate(d, i)])
pu = plan(copy.deepcopy(ux), dt.date(2026, 12, 9), prefs, {"deals": {}})
check("Uber ride promo gets the Uber-rides boost", pu["best_pick"]["merchant"] == "Uber rides" and "Uber rides habit" in pu["best_pick"]["why"])
check("expired Uber promo skipped", pu["skipped"]["expired"] == 1)
mu = matrix(dt.date(2026, 12, 9))
check("card table has an Uber rides row", any(r["category"] == "rideshare" and r["weight"] >= 3 for r in mu["rows"]))

# --- Capital One Shopping source (added 2026-12-22)
from render_digest import build as build_digest  # noqa: E402
q = build_query(yaml.safe_load((ROOT / "config/senders.yaml").read_text()), 3)
check("Capital One Shopping senders are searched", "from:capitaloneshopping.com" in q)
skips = [k.lower() for k in yaml.safe_load((ROOT / "config/senders.yaml").read_text())["skip_subject_keywords"]]
check("Capital One Shopping sign-in emails are skipped", "magic link" in skips)
cx = json.loads((ROOT / "tests/fixtures/c1shopping_2026-12-22.json").read_text())["deals"]
check("C1 Shopping fixture valid", not [e for i, d in enumerate(cx) for e in validate(d, i)])
check("same store's offer variants merge into one deal", len(merge(cx)) == len(cx) - 1)
d22 = dt.date(2026, 12, 22)
pc = plan(copy.deepcopy(cx), d22, prefs, {"deals": {}})
sc = {d["merchant"]: d["score"] for d in pc["new"] + pc["expiring"]}
check("spend-$50-get-$50 outranks spend-$350-get-$200 (big purchase guard)", sc["Tommy Hilfiger"] > sc["Samsung"] and sc["Everlane"] > sc["Samsung"])
check("'up to $1,000' percent offer is not valued at the cap", sc["Skechers"] < 50)
st = {"deals": {}}
t25 = json.loads((ROOT / "tests/fixtures/c1shopping_tommy25.json").read_text())["deals"]
p1 = plan(copy.deepcopy(t25), dt.date(2026, 12, 14), prefs, st)
p2 = plan(copy.deepcopy(cx), d22, prefs, st)
tommy2 = [d for d in p2["new"] + p2["expiring"] if d["merchant"] == "Tommy Hilfiger"]
check("store offer that grows ($25 -> $50) is re-announced as a better offer", len(p1["new"]) == 1 and tommy2 and tommy2[0].get("upgrade"))
p3 = plan(copy.deepcopy(cx), d22 + dt.timedelta(days=1), prefs, st)
check("same better offer is not repeated next day", not [d for d in p3["new"] if d["merchant"] == "Tommy Hilfiger"])
_, _, txt = build_digest(pc, matrix(d22), settings, {"emails": 8, "web": 0}, False)
more = txt.split("MORE NEW DEALS")[1].split("\n\n")[0] if "MORE NEW DEALS" in txt else ""
check("at most 3 Capital One Shopping offers listed a day", more.count("Capital One Shopping") <= 3)

print("SELFTEST", "FAILED: " + ", ".join(fail) if fail else "OK")
sys.exit(1 if fail else 0)
