#!/usr/bin/env python3
"""Fail if anything that looks like personal data is in the repo.

Checks every tracked text file for:
  * email addresses (except example.com, noreply@anthropic.com and the banks' public sender domains)
  * long digit runs (card / account numbers)
  * Gmail thread/message IDs (16 hex chars)
  * card "last 4" hints that aren't the obvious fakes (1111, 2222, 0000)
  * any word listed in an optional, git-ignored `.privacy-denylist` file (your real name, email, etc.)

Usage: python3 scripts/privacy_scan.py      (exit 1 on any finding; CI runs this on every push)
"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ALLOWED_EMAIL_DOMAINS = ("example.com", "anthropic.com", "chase.com", "capitalone.com", "discover.com", "paypal.com",
                         "uber.com")  # companies' public sender addresses, not personal data
FAKE_LAST4 = {"1111", "2222", "0000"}
PATTERNS = {
    "email address": re.compile(r"[\w.+-]+@([\w-]+\.)+[a-z]{2,}", re.I),
    "long digit run (account number?)": re.compile(r"(?<![\w.])\d{12,19}(?![\w.])"),
    "Gmail thread/message id": re.compile(r"\b1[0-9a-f]{15}\b"),
    "real-looking card last4": re.compile(r'email_hint_last4:\s*"(\d{4})"'),
}


def tracked_files() -> list[pathlib.Path]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = [ROOT / f for f in out.splitlines()]
    except Exception:  # noqa: BLE001  (not a git checkout yet)
        files = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]
    return [f for f in files if f.suffix not in (".png", ".jpg", ".gif") and f.name != ".privacy-denylist"]


def main() -> int:
    deny_file = ROOT / ".privacy-denylist"
    deny = [w.strip().lower() for w in deny_file.read_text().splitlines()
            if w.strip() and not w.startswith("#")] if deny_file.exists() else []
    findings = []
    for f in tracked_files():
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        rel = f.relative_to(ROOT)
        for n, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            for label, rx in PATTERNS.items():
                for m in rx.finditer(line):
                    if label == "email address" and m.group(0).lower().endswith(ALLOWED_EMAIL_DOMAINS):
                        continue
                    if label == "real-looking card last4" and m.group(1) in FAKE_LAST4:
                        continue
                    findings.append(f"{rel}:{n}: {label}: {m.group(0)[:40]}")
            for w in deny:
                if w in low:
                    findings.append(f"{rel}:{n}: denylisted term")
    if findings:
        print("PRIVACY SCAN FAILED:\n- " + "\n- ".join(findings))
        return 1
    print(f"PRIVACY SCAN OK ({len(tracked_files())} files, {len(deny)} denylist terms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
