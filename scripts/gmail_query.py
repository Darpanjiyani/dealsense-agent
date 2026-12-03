#!/usr/bin/env python3
"""Build the Gmail search query from config/senders.yaml.

Usage: python3 scripts/gmail_query.py [--days N] [--first-run]
Prints one Gmail query string. Allowed promo domains only, blocked senders
excluded, already-processed mail excluded.
"""
import argparse
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent


def build_query(cfg: dict, days: int) -> str:
    allow = [d for domains in cfg["allow"].values() for d in domains]
    froms = " OR ".join(f"from:{d}" for d in allow)
    blocks = " ".join(f"-from:{b}" for b in cfg["block"])
    label = cfg["processed_label"].replace("/", "-")
    return f"newer_than:{days}d ({froms}) {blocks} -label:{label}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int)
    p.add_argument("--first-run", action="store_true")
    a = p.parse_args()
    cfg = yaml.safe_load((ROOT / "config/senders.yaml").read_text())
    days = a.days or (cfg["lookback_days_first_run"] if a.first_run else cfg["lookback_days_daily"])
    print(build_query(cfg, days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
