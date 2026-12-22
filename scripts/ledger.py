#!/usr/bin/env python3
"""Dedup ledger + scoring -> today's digest plan.

Rules (the "no duplicates" contract):
  * A deal is shown as NEW exactly once (first day its fingerprint is seen).
  * It is shown ONE more time as EXPIRING when <=2 days remain and it was first shown >=2 days ago
    (a new deal that already has <=3 days left goes straight to "Expiring soon" instead).
  * Re-sent or extended promos keep the same fingerprint and stay quiet while the offer is still running.
  * REPEAT ROUNDS: if the same offer comes back after its previous end date has passed, it is a fresh
    chance to use it, so it starts a new round: shown as new again (tagged "Back again") and gets its
    own expiry reminder. Offers marked `once_per_customer` still show, with a "skip if you used it" note.
  * PER-STORE OFFERS (`dedupe_by: merchant`, e.g. Capital One Shopping): one deal per store; shown again
    only if the offer becomes >=25% bigger (tagged "Better offer").
  * Deals without an end date retire 30 days after last seen; dated deals 120 days after they end
    (kept that long so a returning offer is recognised as "Back again").

Usage:
  python3 scripts/ledger.py plan out/extracted.json [--today YYYY-MM-DD] [--write]
    --write  saves data/seen_deals.json (omit for a dry run)
Writes out/plan.json and prints a summary.
"""
import argparse
import datetime as dt
import json
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import today_local  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from deals import merge, payout, validate  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "data/seen_deals.json"
REMIND_DAYS = 3          # a NEW deal with <= this many days left goes straight to "Expiring soon"
REMIND_AT = 2            # one reminder for already-reported deals at <= 2 days left ...
MIN_GAP = 2              # ... and never within 2 days of first being shown
RETIRE_UNDATED_DAYS = 30
RETIRE_DATED_DAYS = 120  # days after expiry before a dated record is dropped
FREQ_BOOST = {"daily": 2.5, "often": 2.0, "weekly": 1.5}
FRICTION = {"low": 1.0, "medium": 0.8, "high": 0.5}
TYPICAL_SPEND = 50  # $ used to value uncapped percent offers
UPGRADE_FACTOR = 1.25  # a per-store offer (dedupe_by merchant) is re-announced if it pays >=25% more


def days_left(d: dict, today: dt.date):
    return (dt.date.fromisoformat(d["expires"]) - today).days if d.get("expires") else None


def score(d: dict, prefs: dict, today: dt.date) -> tuple[float, str]:
    """Estimated $ value x relevance to you x ease x urgency. Returns (score, why)."""
    v, cap, vt = d.get("value") or 0, d.get("max_reward_usd"), d["value_type"]
    if d.get("est_value_usd") is not None:
        val = float(d["est_value_usd"])
    elif vt in ("fixed_reward", "discount"):
        val = float(cap or v)
    elif vt == "percent_back":  # "up to $1,000" is a ceiling, not what you'd earn: value a typical purchase
        val = min(float(cap), v / 100 * TYPICAL_SPEND) if cap else v / 100 * TYPICAL_SPEND
    elif vt == "points_discount":
        val = v / 100 * TYPICAL_SPEND
    elif d["kind"] == "activation_reminder":
        val = 5.0
    else:
        val = 0.0
    why = [f"~${val:g} value"]

    weights = prefs.get("categories", {})
    w = 5 if d["category"] == "any" else weights.get(d["category"], 0)
    rel = 0.6 + 0.2 * w
    # match favorites on what the deal IS (merchant/offer) plus the extractor's explicit `fits` list,
    # never on free-text notes (a note mentioning Uber Eats doesn't make a DoorDash deal an Uber Eats deal)
    text = " ".join([str(d.get("merchant", "")), str(d.get("offer", ""))] + d.get("fits", [])).lower()
    fav_hit = None
    for fav in prefs.get("favorite_merchants", []):
        if any(k in text for k in fav.get("keywords", [fav["name"].lower()])):
            boost = FREQ_BOOST.get(fav.get("frequency"), 1.5)
            if fav_hit is None or boost > FREQ_BOOST.get(fav_hit.get("frequency"), 1.5):
                fav_hit = fav
    if fav_hit:
        rel *= FREQ_BOOST.get(fav_hit.get("frequency"), 1.5)
        why.append(f"fits your {fav_hit['name']} habit")
    elif d.get("scope", "merchant") == "merchant" and d["category"] != "any":
        rel *= 0.5
        why.append("store you don't usually use")
    planned = next((p for p in prefs.get("planned_purchases") or []
                    if any(k in text for k in p.get("keywords", [p["item"].lower()]))), None)
    if planned:
        rel *= 1.5
        why.append(f"on your planned list ({planned['item']})")
    min_spend = d.get("min_spend_usd") or 0
    if min_spend >= 200 and not (fav_hit or planned):
        rel *= 0.2
        why.append(f"big purchase (${min_spend:g}+): only if you already planned it")
    elif min_spend >= 100 and not (fav_hit or planned):
        rel *= 0.4
        why.append(f"needs ${min_spend:g}+ spend")
    # payback: how much of what you spend comes back ("spend $50, get $50" = 100%)
    reward = float(cap or v or 0)
    ratio = (reward / min_spend) if (vt in ("fixed_reward", "discount") and min_spend) else \
        (v / 100 if vt == "percent_back" and v else None)
    if ratio is not None and ratio >= 0.5:
        rel *= 2.0
        why.append(f"pays back {min(ratio, 1):.0%} of the spend")
    elif ratio is not None and ratio >= 0.25:
        rel *= 1.4
        why.append(f"pays back {ratio:.0%}")

    ease = FRICTION.get(d.get("friction", "low"), 1.0)
    if ease < 1:
        why.append(f"{d.get('friction')} effort")
    left = days_left(d, today)
    urg = 1.3 if left is not None and left <= REMIND_DAYS else 1.1 if left is not None and left <= 7 else 1.0
    return round(val * rel * ease * urg, 1), "; ".join(why)


def is_new_round(rec: dict, today: dt.date) -> bool:
    """The offer is back after its previous window closed -> usable again."""
    prev = rec.get("expires")
    return prev is not None and dt.date.fromisoformat(prev) < today


def plan(extracted: list[dict], today: dt.date, prefs: dict, state: dict) -> dict:
    ledger = state.setdefault("deals", {})
    new, expiring, skipped = [], [], {"already_reported": 0, "expired": 0, "ignored": 0}
    seen_today = set()

    for d in merge(extracted):
        seen_today.add(d["id"])
        if d["kind"] == "ignore":
            skipped["ignored"] += 1
            continue
        left = days_left(d, today)
        if left is not None and left < 0:
            skipped["expired"] += 1
            continue
        rec = ledger.get(d["id"])
        if rec is None or is_new_round(rec, today):
            if rec is None:  # first time ever
                rec = ledger[d["id"]] = {
                    "issuer": d["issuer"], "merchant": d["merchant"], "first_seen": today.isoformat(),
                    "round": 1}
            else:  # same offer back after its last window ended: a fresh chance to use it
                rec["round"] = rec.get("round", 1) + 1
                rec["last_ended"] = rec["expires"]
                d["repeat"] = {"round": rec["round"], "last_ended": rec["expires"],
                               "once_per_customer": bool(d.get("once_per_customer"))}
            rec.update({"offer": d["offer"], "expires": d.get("expires"), "last_seen": today.isoformat(),
                        "reported_new": today.isoformat(), "reminded": None, "deal": d})
            if left is not None and left <= REMIND_DAYS:
                rec["reminded"] = today.isoformat()  # new + expiring = shown once, in Expiring
                expiring.append(d)
            else:
                new.append(d)
        elif d.get("dedupe_by") == "merchant" and payout(d) >= UPGRADE_FACTOR * payout(rec.get("deal") or {}) > 0:
            # same store, clearly better offer (e.g. $25 -> $50 back): worth telling once more
            d["upgrade"] = {"from": rec["deal"]["offer"]}
            rec.update({"offer": d["offer"], "expires": d.get("expires"), "last_seen": today.isoformat(),
                        "reported_new": today.isoformat(), "reminded": None, "deal": d})
            if left is not None and left <= REMIND_DAYS:
                rec["reminded"] = today.isoformat()
                expiring.append(d)
            else:
                new.append(d)
        else:
            rec["last_seen"] = today.isoformat()
            if (d.get("expires") or "") > (rec.get("expires") or ""):
                rec["expires"] = d["expires"]
                rec["deal"]["expires"] = d["expires"]
            skipped["already_reported"] += 1

    # Expiry reminders for deals reported on earlier days (their emails are already processed).
    for fid, rec in list(ledger.items()):
        if fid in seen_today and rec["reported_new"] == today.isoformat():
            continue  # reported (new or new round) today
        left = days_left(rec, today)
        gap = (today - dt.date.fromisoformat(rec["reported_new"])).days
        if left is not None and 0 <= left <= REMIND_AT and gap >= MIN_GAP and not rec.get("reminded"):
            rec["reminded"] = today.isoformat()
            expiring.append(rec["deal"])
        # retire old records to keep the ledger small
        if (left is not None and left < -RETIRE_DATED_DAYS) or (
            left is None and (today - dt.date.fromisoformat(rec["last_seen"])).days > RETIRE_UNDATED_DAYS):
            del ledger[fid]

    for d in new + expiring:
        d["score"], d["why"] = score(d, prefs, today)
        d["days_left"] = days_left(d, today)
    new.sort(key=lambda d: -d["score"])
    expiring.sort(key=lambda d: (d["days_left"], -d["score"]))
    pool = [d for d in new + expiring if d["kind"] in ("deal", "perk")]
    best = max(pool, key=lambda d: d["score"]) if pool else None
    to_activate = [d for d in new + expiring if d.get("activation_required")]
    state["updated_at"] = today.isoformat()
    return {"date": today.isoformat(), "best_pick": best, "new": new, "expiring": expiring,
            "to_activate": to_activate, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan"])
    ap.add_argument("path")
    ap.add_argument("--today", default=None)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else today_local()
    raw = json.load(open(a.path, encoding="utf-8"))
    deals = raw["deals"] if isinstance(raw, dict) else raw
    errs = [e for i, d in enumerate(deals) for e in validate(d, i)]
    if errs:
        print("INVALID:\n- " + "\n- ".join(errs))
        return 1
    prefs = yaml.safe_load((ROOT / "config/preferences.yaml").read_text())
    state = json.loads(STATE.read_text())
    p = plan(deals, today, prefs, state)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    (out / "plan.json").write_text(json.dumps(p, indent=2))
    if a.write:
        STATE.write_text(json.dumps(state, indent=2, sort_keys=True))
    b = p["best_pick"]
    print(f"{today}: {len(p['new'])} new, {len(p['expiring'])} expiring, {len(p['to_activate'])} to activate; "
          f"skipped {p['skipped']}; ledger {'saved' if a.write else 'NOT saved (dry run)'}")
    if b:
        print(f"Best pick: {b['merchant']} | score {b['score']} | {b['why']}")
    for d in p["expiring"] + p["new"]:
        print(f"  {d['score']:>5}  {d['kind']:<19} {d['merchant'][:30]:<30} {d['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
