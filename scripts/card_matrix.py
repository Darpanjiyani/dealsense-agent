#!/usr/bin/env python3
"""Which card to use for each spending category on a given date, plus time-based reminders.

Pure function of config/cards.yaml + config/preferences.yaml + the date. No network.

Usage:
  python3 scripts/card_matrix.py                  # today, text
  python3 scripts/card_matrix.py --date 2027-01-05 --json
"""
import argparse
import calendar
import datetime as dt
import json
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import today_local  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Display order and labels. Categories with a habit weight in preferences.yaml are sorted first.
CATEGORIES = {
    "food_delivery": "Uber Eats / food delivery",
    "dining": "Restaurants (sit-down, takeout)",
    "groceries": "Groceries",
    "online_shopping": "Amazon / online shopping",
    "gas": "Gas",
    "drugstores": "Drugstores",
    "utilities": "Utilities (phone, internet, power)",
    "entertainment": "Entertainment",
    "streaming": "Streaming",
    "home_improvement": "Home improvement",
    "department_stores": "Department stores",
    "rideshare": "Uber rides / rideshare",
    "travel": "Travel",
    "everything_else": "Everything else",
}
# A category can also earn another category's rate (e.g. delivery earns Chase "dining").
ALSO_COUNTS_AS = {"food_delivery": ["dining"]}
PAYPAL_NAMES = {"dining": "Restaurants", "groceries": "Groceries", "gas": "Fuel",
                "apparel": "Apparel", "rideshare": "Rideshare & Transit"}
PAYPAL_CHOICE_MAP = {"fuel": "gas", "rideshare_transit": "rideshare"}


def pretty(cats: list[str]) -> str:
    return ", ".join(CATEGORIES.get(c, c).split(" (")[0].split(" /")[0].lower() for c in cats)


def quarter_key(d: dt.date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def quarter_bounds(d: dt.date) -> tuple[dt.date, dt.date]:
    q = (d.month - 1) // 3
    start = dt.date(d.year, 3 * q + 1, 1)
    end_m = 3 * q + 3
    return start, dt.date(d.year, end_m, calendar.monthrange(d.year, end_m)[1])


def next_quarter_key(d: dt.date) -> str:
    _, end = quarter_bounds(d)
    return quarter_key(end + dt.timedelta(days=1))


def candidates(cat: str, cards: dict, day: dt.date) -> list[dict]:
    """Every (card, rate, condition) that applies to this category on this day."""
    keys = [cat] + ALSO_COUNTS_AS.get(cat, [])
    out = []
    for cid, c in cards.items():
        base = float(c.get("base_rate", 0))
        best = {"card": cid, "name": c["name"], "short": c.get("short_name", c["name"]), "type": c["type"],
                "rate": base, "condition": None}
        # fixed categories
        for k in keys:
            r = (c.get("categories") or {}).get(k)
            if r and r > best["rate"]:
                best = {**best, "rate": float(r), "condition": None}
        # rotating quarterly (Discover)
        rot = c.get("rotating")
        if rot:
            q = (rot.get("quarters") or {}).get(quarter_key(day))
            if q and cat not in rot.get("excludes", []) and any(k in q["categories"] for k in keys):
                if rot["rate"] > best["rate"]:
                    done = q.get("activated") is True
                    best = {**best, "rate": float(rot["rate"]), "confirmed": done,
                            "condition": f"activated for {quarter_key(day)}; "
                                         f"first ${rot['quarterly_cap_usd']:,}/quarter"}
        # monthly choice (PayPal debit)
        mc = c.get("monthly_choice")
        if mc:
            choices = [PAYPAL_CHOICE_MAP.get(x, x) for x in mc["choose_from"]]
            # only ONE category per month: use the confirmed pick for this month, else the recommended one
            picked = (mc.get("selections") or {}).get(f"{day:%Y-%m}")
            sel = picked or mc.get("recommended_selection")
            sel = PAYPAL_CHOICE_MAP.get(sel, sel)
            if sel in choices and sel in keys and mc["rate"] > best["rate"]:
                label = PAYPAL_NAMES.get(sel, sel)
                cond = (f"{label} picked for {day:%B}" if picked else f"{label} is your PayPal 5% pick this month") \
                    + f"; first ${mc['monthly_cap_usd']:,}/month"
                if cat == "food_delivery":
                    cond += "; Uber Eats coding reported by users, not guaranteed"
                best = {**best, "rate": float(mc["rate"]), "condition": cond, "confirmed": bool(picked)}
        if best["rate"] > 0:
            out.append(best)
    # rank: rate, then credit over debit, then unconditional over conditional
    out.sort(key=lambda x: (-x["rate"], x["type"] != "credit", x["condition"] is not None))
    return out


def matrix(day: dt.date) -> dict:
    cfg = yaml.safe_load((ROOT / "config/cards.yaml").read_text())
    prefs = yaml.safe_load((ROOT / "config/preferences.yaml").read_text())
    cards, weights = cfg["cards"], prefs.get("categories", {})
    rows = []
    for cat, label in CATEGORIES.items():
        cands = candidates(cat, cards, day)
        if not cands:
            continue
        best = cands[0]
        fallback = next((c for c in cands[1:] if c["condition"] is None and c["card"] != best["card"]), None)
        rows.append({"category": cat, "label": label, "weight": weights.get(cat, 0),
                     "best": best, "fallback": fallback if best["condition"] and not best.get("confirmed") else None})
    rows.sort(key=lambda r: -r["weight"])
    return {"date": day.isoformat(), "rows": rows, "reminders": reminders(day, cards)}


def reminders(day: dt.date, cards: dict) -> list[dict]:
    out = []
    for cid, c in cards.items():
        mc = c.get("monthly_choice")
        if mc:
            rec = PAYPAL_NAMES.get(mc.get("recommended_selection"), mc.get("recommended_selection"))
            last = calendar.monthrange(day.year, day.month)[1]
            if day.day <= 3 and f"{day:%Y-%m}" not in (mc.get("selections") or {}):
                out.append({"type": "activate", "card": c["name"], "urgency": "high",
                            "text": f"Pick your PayPal Debit 5% category for {day:%B} in the PayPal app "
                                    f"(recommended: {rec}). Purchases before you pick don't earn 5%."})
            elif day.day == last:
                out.append({"type": "heads_up", "card": c["name"], "urgency": "medium",
                            "text": f"Your PayPal 5% category resets tomorrow. Re-pick {rec} on the 1st."})
        rot = c.get("rotating")
        if rot:
            qk, nk = quarter_key(day), next_quarter_key(day)
            start, end = quarter_bounds(day)
            q, nq = rot["quarters"].get(qk), rot["quarters"].get(nk)
            if not q:
                out.append({"type": "data_gap", "card": c["name"], "urgency": "medium",
                            "text": f"Discover {qk} categories unknown. Check public sources."})
            elif q.get("activated") is not True:
                early = (day - start).days < 14
                out.append({"type": "activate", "card": c["name"], "urgency": "high" if early else "medium",
                            "text": f"Activate Discover 5% for {qk} ({pretty(q['categories'])}) if you haven't. "
                                    f"Not retroactive; {(end - day).days + 1} day(s) of 5% left this quarter."})
            if (end - day).days < 21:
                if nq:
                    v = "" if nq.get("verified", True) else " (unconfirmed)"
                    out.append({"type": "heads_up", "card": c["name"], "urgency": "low",
                                "text": f"Discover {nk} 5%{v}: {pretty(nq['categories'])}. "
                                        f"Current 5% ({pretty(q['categories']) if q else '-'}) ends {end:%b %d}."})
                else:
                    out.append({"type": "data_gap", "card": c["name"], "urgency": "low",
                                "text": f"Discover {nk} categories not announced yet."})
    return out


def as_text(m: dict) -> str:
    lines = [f"Card to use, {m['date']}"]
    for r in m["rows"]:
        b = r["best"]
        s = f"- {r['label']}: {b['name']} {b['rate']:g}%"
        if b["condition"]:
            s += f" ({b['condition']})" if b.get("confirmed") else f" (if {b['condition']})"
        if r["fallback"]:
            f = r["fallback"]
            s += f"; otherwise {f['name']} {f['rate']:g}%"
        lines.append(s)
    if m["reminders"]:
        lines.append("\nReminders")
        lines += [f"- [{x['urgency']}] {x['text']}" for x in m["reminders"]]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    m = matrix(dt.date.fromisoformat(a.date) if a.date else today_local())
    print(json.dumps(m, indent=2) if a.json else as_text(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
