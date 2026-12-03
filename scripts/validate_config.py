#!/usr/bin/env python3
"""Sanity-check DealSense config before every run. Exits non-zero on problems."""
import json
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
errors: list[str] = []


def load(name):
    try:
        return yaml.safe_load((ROOT / "config" / name).read_text())
    except Exception as e:  # noqa: BLE001
        errors.append(f"{name}: cannot parse ({e})")
        return {}


cards = load("cards.yaml")
senders = load("senders.yaml")
prefs = load("preferences.yaml")
settings = load("settings.yaml")

# Wallet
for key, c in (cards.get("cards") or {}).items():
    for f in ("name", "issuer", "type", "base_rate"):
        if f not in c:
            errors.append(f"cards.{key}: missing '{f}'")
    if c.get("type") not in ("credit", "debit"):
        errors.append(f"cards.{key}: type must be credit or debit")

# Privacy: nothing that looks like a card or account number anywhere in config/
for path in (ROOT / "config").glob("*.yaml"):
    if re.search(r"\b\d{12,19}\b", path.read_text()):
        errors.append(f"{path.name}: contains a long digit string (card/account number?)")

# Senders: an allowed domain must never also be blocked
allowed = {d for ds in (senders.get("allow") or {}).values() for d in ds}
for b in senders.get("block") or []:
    if b in allowed:
        errors.append(f"senders: {b} is both allowed and blocked")

# Settings
if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", str(settings.get("recipient", ""))):
    errors.append("settings.recipient is not a valid email")

# State file
try:
    state = json.loads((ROOT / "data/seen_deals.json").read_text())
    assert isinstance(state.get("deals"), dict)
except Exception as e:  # noqa: BLE001
    errors.append(f"data/seen_deals.json invalid ({e})")

if errors:
    print("CONFIG ERRORS:\n- " + "\n- ".join(errors))
    sys.exit(1)
print(f"Config OK: {len(cards['cards'])} cards, {len(allowed)} promo domains, "
      f"{len(prefs.get('categories', {}))} categories, recipient {settings['recipient']}")
