#!/usr/bin/env python3
"""Render the daily digest email (HTML + plain text + subject) from out/plan.json.

Design rules (learned from the Gmail Android app):
  * INLINE STYLES ONLY. The Gmail app drops <style> blocks, so classes silently do nothing.
  * Phone-first: one column, generous spacing, short lines, no wide tables.
  * The card plan is grouped by card ("Discover it 5%: Restaurants · Utilities"), not one row per category.

Usage:
  python3 scripts/render_digest.py [--today YYYY-MM-DD] [--emails N] [--skipped-subjects N] [--web N] [--test]
Writes out/digest.html, out/digest.txt, out/subject.txt
"""
import argparse
import datetime as dt
import html
import json
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from card_matrix import matrix  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
ISSUER_COLOR = {"Chase": "#117ACA", "Discover": "#E5660C", "Capital One": "#C8102E",
                "PayPal": "#003087", "Uber": "#000000", "Capital One Shopping": "#00796B", "Public": "#555555"}
SHORT_LABEL = {
    "food_delivery": "Uber Eats", "dining": "Restaurants", "groceries": "Groceries",
    "online_shopping": "Amazon & online", "gas": "Gas", "drugstores": "Drugstores",
    "utilities": "Phone & internet bills", "entertainment": "Entertainment", "streaming": "Streaming",
    "home_improvement": "Home improvement", "department_stores": "Department stores",
    "rideshare": "Uber rides", "travel": "Travel", "everything_else": "everything else",
}
# inline style snippets (kept short: they are repeated)
F = "font-family:Roboto,Helvetica,Arial,sans-serif;"
H = F + "font-size:13px;font-weight:700;letter-spacing:.6px;text-transform:uppercase;color:#6b7280;padding:22px 0 8px;"
SMALL = "font-size:12px;color:#6b7280;"

e = html.escape


# ---------- helpers ----------
def gmail_link(thread_id: str, recipient: str) -> str:
    return f"https://mail.google.com/mail/?authuser={recipient}#all/{thread_id}"


def source_link(d: dict, recipient: str) -> str:
    for s in d.get("sources", []):
        if s.get("type") == "email" and s.get("thread_id"):
            return gmail_link(s["thread_id"], recipient)
        if s.get("type") == "web" and str(s.get("url", "")).startswith("https://"):
            return s["url"]
    return ""


def ends(d: dict) -> str:
    left = d.get("days_left")
    if left is None:
        return "No end date"
    if left == 0:
        return "Ends today"
    if left == 1:
        return "Ends tomorrow"
    return f"Ends {dt.date.fromisoformat(d['expires']):%b %-d}"


def when(d: dict) -> str:
    """End date, prefixed with a "Back again" tag when this is a repeat round of an offer."""
    if d.get("upgrade"):
        return f"⬆ Better offer than before · {ends(d)}"
    r = d.get("repeat")
    if not r:
        return ends(d) + (" · single-use" if d.get("once_per_customer") else "")
    tag = "🔁 Back again"
    if r.get("once_per_customer"):
        tag += " (one per customer: skip if you used it last time)"
    return f"{tag} · {ends(d)}"


def short_value(d: dict) -> str:
    v, cap, vt = d.get("value"), d.get("max_reward_usd"), d["value_type"]
    if vt in ("fixed_reward", "discount") and (cap or v):
        return f"${cap or v:g}"
    if vt == "percent_back" and v:
        return f"{v:g}% back" + (f" (max ${cap:g})" if cap else "")
    return ""


def row(inner: str, pad: str = "0") -> str:
    return f'<tr><td style="padding:{pad};">{inner}</td></tr>\n'


def heading(text: str) -> str:
    return row(f'<div style="{H}">{e(text)}</div>')


def deal_block(d: dict, rcpt: str, best: bool = False) -> str:
    color = ISSUER_COLOR.get(d["issuer"], "#555")
    link = source_link(d, rcpt)
    src = f' · <a href="{e(link)}" style="color:#6b7280;">email</a>' if link else ""
    title_size = "19px" if best else "16px"
    bg = "#fff8e6" if best else "#ffffff"
    return row(
        f'<div style="{F}background:{bg};border:1px solid #e5e7eb;border-left:4px solid {color};'
        f'border-radius:8px;padding:14px 16px;">'
        f'<div style="font-size:12px;font-weight:700;color:{color};">{e(d["issuer"])} · {e(d["merchant"])}</div>'
        f'<div style="font-size:{title_size};font-weight:700;color:#111827;line-height:1.35;padding:6px 0 8px;">{e(d["offer"])}</div>'
        f'<div style="font-size:14px;color:#374151;line-height:1.45;">👉 {e(d["action"])}</div>'
        f'<div style="{SMALL}padding-top:8px;">{e(when(d))}{src}</div>'
        f'</div>', "0 0 10px")


def compact_line(d: dict, rcpt: str) -> str:
    """One-line deal for lower-ranked items: keeps the email short."""
    link = source_link(d, rcpt)
    title = e(d["merchant"])
    a = f'<a href="{e(link)}" style="color:#111827;text-decoration:none;">{title}</a>' if link else title
    return row(
        f'<div style="{F}border-top:1px solid #f0f1f3;padding:10px 0;">'
        f'<div style="font-size:15px;font-weight:600;color:#111827;">{a}</div>'
        f'<div style="font-size:13px;color:#4b5563;line-height:1.4;padding-top:2px;">{e(d["offer"])}</div>'
        f'<div style="{SMALL}padding-top:3px;">{e(d["issuer"])} · {e(when(d))}</div></div>')


def card_groups(m: dict) -> list[dict]:
    """Group categories by (card, rate): 'Discover it 5%: Restaurants · Utilities · Entertainment'."""
    groups: dict[tuple, dict] = {}
    for r in m["rows"]:
        b = r["best"]
        if r["category"] != "everything_else" and r["weight"] < 3 and b["rate"] <= 1.5:
            continue  # low-priority categories at the default rate fold into "everything else"
        key = (b["short"], b["rate"], b.get("confirmed", False), b["condition"] is not None)
        g = groups.setdefault(key, {"card": b["short"], "rate": b["rate"], "cats": [], "notes": set(),
                                    "confirmed": b.get("confirmed", False), "conditional": b["condition"] is not None})
        g["cats"].append(r["category"])
        if b["condition"]:
            g["notes"].add(b["condition"])
    out = sorted(groups.values(), key=lambda g: (-g["rate"], "everything_else" in g["cats"]))
    for g in out:  # "everything else" always last within its group
        g["cats"].sort(key=lambda c: c == "everything_else")
    return out


def group_note(g: dict) -> str:
    if not g["notes"]:
        return ""
    n = sorted(g["notes"])[0]
    cap = n.split("; ")[-1] if "first $" in n else ""
    head = n.split("; ")[0]
    return (f"{head} · {cap}" if g["confirmed"] else f"if {head}" + (f" · {cap}" if cap else "")).replace("2026-Q", "Q")


def cards_section(m: dict) -> str:
    rows = []
    for i, g in enumerate(card_groups(m)):
        cats = " · ".join(SHORT_LABEL.get(c, c) for c in g["cats"])
        cats = cats[0].upper() + cats[1:]
        note = group_note(g)
        note_html = f'<div style="{SMALL}padding-top:3px;">{e(note)}</div>' if note else ""
        border = "" if i == 0 else "border-top:1px solid #f0f1f3;"
        rows.append(row(
            f'<div style="{F}{border}padding:10px 0;">'
            f'<div style="font-size:15px;color:#111827;"><b>{e(g["card"])}</b> '
            f'<span style="color:#0a7d32;font-weight:700;">{g["rate"]:g}%</span></div>'
            f'<div style="font-size:14px;color:#374151;padding-top:2px;">{e(cats)}</div>{note_html}</div>'))
    return "".join(rows)


def bullets(items: list[str]) -> str:
    return "".join(row(f'<div style="{F}font-size:14px;color:#374151;line-height:1.45;padding:5px 0;">☐ {x}</div>')
                   for x in items)


# ---------- build ----------
def build(plan: dict, m: dict, settings: dict, stats: dict, test: bool) -> tuple[str, str, str]:
    rcpt = settings["recipient"]
    today = dt.date.fromisoformat(plan["date"])
    dg = settings["digest"]
    best = plan["best_pick"]
    best_id = best and best.get("id")
    min_score = float(dg.get("min_score", 2))
    pool = [d for d in plan["new"] if d.get("id") != best_id and d["kind"] in ("deal", "perk")]
    expiring = [d for d in plan["expiring"] if d.get("id") != best_id]
    # Cap busy sources across the WHOLE email (best pick + expiring + new), keeping each source's top scorers.
    caps = dg.get("max_per_source", {})  # e.g. Capital One Shopping sends ~5 offers a day: show the best 3
    allowed, capped_out = set(), 0
    for src, cap in caps.items():
        cands = {d.get("id"): d for d in ([best] if best else []) + expiring + pool if d["issuer"] == src}
        ranked = sorted(cands.values(), key=lambda d: (d.get("id") != best_id, -d["score"]))  # best pick keeps its slot
        allowed |= {d.get("id") for d in ranked[:cap]}
        capped_out += max(0, len(ranked) - cap)
    ok = lambda d: d["issuer"] not in caps or d.get("id") in allowed  # noqa: E731
    expiring = [d for d in expiring if ok(d)]
    shown_pool = [d for d in pool if ok(d)]
    new_rest = [d for d in shown_pool if d["score"] >= min_score][: dg["max_top_deals"]]
    hidden = len(shown_pool) - len(new_rest) + capped_out

    # to-dos: time-based reminders first, then deal activations (short form)
    todos = [e(x["text"]) for x in m["reminders"] if x["type"] == "activate"]
    # deal cards already show their own 👉 step, so only list app-level reminders here (no repeats)
    for d in plan["to_activate"]:
        if d["kind"] == "activation_reminder":
            todos.append(f"<b>{e(d['issuer'])}:</b> {e(d['action'])}")
    ahead = [e(x["text"]) for x in m["reminders"] if x["type"] in ("heads_up", "data_gap")]

    # subject
    bits = [f"DealSense · {today:%a %b %-d}"]
    if best:
        val = short_value(best)
        bits.append(f"{best['issuer']} {val}".strip() if val else best["issuer"])
    if expiring:
        bits.append(f"{len(expiring)} expiring")
    if not best and not expiring:
        bits.append("no new deals")
    subject = ("[TEST] " if test else "") + " · ".join(bits)

    # html body
    p = []
    if test:
        p.append(row(f'<div style="{F}background:#fff3cd;color:#7a5b00;font-size:12px;padding:8px 12px;border-radius:6px;">'
                     f'Test digest</div>', "0 0 6px"))
    p.append(heading("⭐ Best pick today"))
    if best:
        p.append(deal_block(best, rcpt, best=True))
    else:
        p.append(row(f'<div style="{F}font-size:15px;color:#374151;">No new deals today. Your card plan below still applies.</div>'))
    if expiring:
        p.append(heading("⏰ Expiring soon"))
        p += [deal_block(d, rcpt) for d in expiring]
    if new_rest:
        p.append(heading("🆕 More new deals"))
        p += [compact_line(d, rcpt) for d in new_rest]
    if todos:
        p.append(heading("✅ To do"))
        p.append(bullets(todos))
    p.append(heading("💳 Which card to use"))
    p.append(cards_section(m))
    if ahead:
        p.append(heading("📅 Coming up"))
        p.append(bullets(ahead).replace("☐ ", "• "))

    s = plan["skipped"]
    foot_bits = [f"{stats['emails']} emails checked", f"{stats['web']} web results"]
    skipped = stats.get("subject_skipped", 0) + s["ignored"] + s["expired"] + hidden
    if skipped:
        foot_bits.append(f"{skipped} skipped")
    footer = " · ".join(foot_bits) + ". Links open the original email in your Gmail. DealSense never logs in to your banks."

    html_doc = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:0;background:#f3f4f6;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;"><tr><td align="center" style="padding:12px 8px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:12px;">'
        f'<tr><td style="padding:20px 20px 4px;{F}"><div style="font-size:22px;font-weight:800;color:#111827;">DealSense</div>'
        f'<div style="{SMALL}font-size:13px;padding-top:2px;">{today:%A, %B %-d}</div></td></tr>'
        '<tr><td style="padding:0 20px 20px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">\n'
        + "".join(p)
        + row(f'<div style="{F}{SMALL}font-size:11px;line-height:1.5;padding-top:22px;">{e(footer)}</div>')
        + '</table></td></tr></table></td></tr></table></body></html>')

    # plain text
    t = [subject, ""]
    if best:
        t += ["BEST PICK TODAY", f"{best['issuer']} · {best['merchant']}", best["offer"], f"-> {best['action']}", when(best), ""]
    else:
        t += ["No new deals today.", ""]
    if expiring:
        t += ["EXPIRING SOON"] + [f"- {d['issuer']} · {d['merchant']}: {d['offer']} ({when(d)})" for d in expiring] + [""]
    if new_rest:
        t += ["MORE NEW DEALS"] + [f"- {d['issuer']} · {d['merchant']}: {d['offer']} ({when(d)})" for d in new_rest] + [""]
    if todos:
        t += ["TO DO"] + [f"- {html.unescape(x).replace('<b>', '').replace('</b>', '')}" for x in todos] + [""]
    t.append("WHICH CARD TO USE")
    for g in card_groups(m):
        cats = " · ".join(SHORT_LABEL.get(c, c) for c in g["cats"])
        note = group_note(g)
        t.append(f"- {g['card']} {g['rate']:g}%: {cats}" + (f" ({note})" if note else ""))
    if ahead:
        t += ["", "COMING UP"] + [f"- {html.unescape(x)}" for x in ahead]
    t += ["", footer]
    return subject, html_doc, "\n".join(t)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", default=None)
    ap.add_argument("--emails", type=int, default=0)
    ap.add_argument("--skipped-subjects", type=int, default=0)
    ap.add_argument("--web", type=int, default=0)
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    plan = json.loads((OUT / "plan.json").read_text())
    day = dt.date.fromisoformat(a.today or plan["date"])
    settings = yaml.safe_load((ROOT / "config/settings.yaml").read_text())
    stats = {"emails": a.emails, "web": a.web, "subject_skipped": a.skipped_subjects}
    subject, html_doc, text = build(plan, matrix(day), settings, stats, a.test)
    (OUT / "subject.txt").write_text(subject)
    (OUT / "digest.html").write_text(html_doc)
    (OUT / "digest.txt").write_text(text)
    print(f"subject: {subject}\nhtml: {len(html_doc):,} chars, text: {len(text):,} chars")
    return 0


if __name__ == "__main__":
    sys.exit(main())
