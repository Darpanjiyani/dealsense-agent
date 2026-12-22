#!/usr/bin/env python3
"""Deal schema, validation, fingerprinting and in-batch merging.

A "deal" is one JSON object (see REQUIRED / ENUMS below). The extraction step
(Claude reading cleaned emails) writes a list of them; this script checks them.

Fingerprint = issuer + merchant + offer shape (type, value, cap, min spend).
Expiry is NOT part of the fingerprint, so a promo re-sent or extended keeps
the same ID and just updates its expiry. If it comes back AFTER its previous
end date, ledger.py treats it as a new round and shows it again.

Optional field `dedupe_by: "merchant"` = one deal per store whatever the offer size (used for
Capital One Shopping, which emails several variants of the same store offer). Within a batch the
biggest variant wins; ledger.py re-announces it only if the offer gets meaningfully better.

Optional field `once_per_customer: true` = the offer text says it can only be
used once per account (e.g. "first order", "one-time use"). A repeat round of
such an offer is still shown, with a "skip if you used it" note.

Usage:
  python3 scripts/deals.py check FILE.json            # validate + merge + print table
  python3 scripts/deals.py check FILE.json --today 2026-12-02
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import today_local  # noqa: E402

REQUIRED = ["issuer", "card", "merchant", "offer", "kind", "value_type",
            "activation_required", "action", "category", "sources"]
ENUMS = {
    "kind": {"deal", "activation_reminder", "perk", "ignore"},
    "value_type": {"percent_back", "fixed_reward", "discount", "points_discount", "perk", "none"},
    "issuer": {"Chase", "Discover", "Capital One", "PayPal", "Uber", "Capital One Shopping", "Public"},
}


def norm(s) -> str:
    return re.sub(r"[^a-z0-9%$.]+", " ", str(s or "").lower()).strip()


def payout(d: dict) -> float:
    """The reward a deal pays at most (for comparing variants of the same store offer)."""
    return float(d.get("max_reward_usd") or d.get("value") or 0)


def fingerprint(d: dict) -> str:
    if d.get("dedupe_by") == "merchant":
        key = "|".join([norm(d["issuer"]), norm(d["merchant"]), "per-merchant"])
    else:
        key = "|".join([norm(d["issuer"]), norm(d["merchant"]), d["value_type"],
                        norm(d.get("value")), norm(d.get("max_reward_usd")), norm(d.get("min_spend_usd"))])
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def validate(d: dict, i: int) -> list[str]:
    errs = [f"deal[{i}] missing '{k}'" for k in REQUIRED if k not in d]
    for k, allowed in ENUMS.items():
        if k in d and d[k] not in allowed:
            errs.append(f"deal[{i}] {k}={d[k]!r} not in {sorted(allowed)}")
    if d.get("expires"):
        try:
            dt.date.fromisoformat(d["expires"])
        except ValueError:
            errs.append(f"deal[{i}] expires must be YYYY-MM-DD")
    for s in d.get("sources", []):
        if s.get("type") == "email" and not s.get("thread_id"):
            errs.append(f"deal[{i}] email source needs thread_id")
    if re.search(r"\b\d{12,19}\b", json.dumps(d)):
        errs.append(f"deal[{i}] contains a long digit string (account number?)")
    return errs


def merge(deals: list[dict]) -> list[dict]:
    """Collapse duplicates within one batch; keep all sources and the latest expiry."""
    out: dict[str, dict] = {}
    for d in deals:
        d = dict(d)
        d["id"] = fingerprint(d)
        if d["id"] in out:
            o = out[d["id"]]
            if d.get("dedupe_by") == "merchant" and payout(d) > payout(o):
                srcs = o["sources"] + [s for s in d["sources"] if s not in o["sources"]]
                o.clear(); o.update(d); o["sources"] = srcs  # keep the biggest variant of this store's offer
                continue
            o["sources"] += [s for s in d["sources"] if s not in o["sources"]]
            if (d.get("expires") or "") > (o.get("expires") or ""):
                o["expires"] = d["expires"]
        else:
            out[d["id"]] = d
    return list(out.values())


def status(d: dict, today: dt.date) -> str:
    if d["kind"] == "ignore":
        return "ignored"
    if d.get("expires"):
        left = (dt.date.fromisoformat(d["expires"]) - today).days
        if left < 0:
            return "expired"
        if left <= 3:
            return f"EXPIRES in {left}d"
        return f"{left}d left"
    return "no end date"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check"])
    ap.add_argument("path")
    ap.add_argument("--today", default=None)
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else today_local()
    raw = json.load(open(a.path, encoding="utf-8"))
    deals = raw["deals"] if isinstance(raw, dict) else raw
    errs = [err for i, d in enumerate(deals) for err in validate(d, i)]
    if errs:
        print("INVALID:\n- " + "\n- ".join(errs))
        return 1
    merged = merge(deals)
    n_src = sum(len(d["sources"]) for d in deals)
    print(f"{len(deals)} extracted items from {n_src} email refs -> {len(merged)} unique after merge\n")
    order = {"deal": 0, "activation_reminder": 1, "perk": 2, "ignore": 3}
    for d in sorted(merged, key=lambda d: (order[d["kind"]], d.get("expires") or "9999")):
        st = status(d, today)
        print(f"[{d['id']}] {d['kind']:<19} {d['issuer']:<11} {d['merchant'][:28]:<28} | {st:<14} | {d['offer'][:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
