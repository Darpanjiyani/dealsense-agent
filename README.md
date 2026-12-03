# DealSense

[![CI](https://github.com/Darpanjiyani/dealsense-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Darpanjiyani/dealsense-agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**A personal AI agent that reads my credit card and bank promo emails every morning, removes everything I've already seen, picks the single best deal for my habits, and emails me one short digest. It never logs in to a bank.**

I kept missing card-linked offers, rotating 5% categories and "activate by" deadlines across four banks. DealSense runs automatically every day at 5:45 AM and turns roughly 40 promo emails a month into one 30-second read.

> This public repo uses **example data only**: a sample wallet, fake email thread IDs and a placeholder address. My real configuration and deal history live in a private copy.

<p align="center"><img src="docs/digest-example.png" width="360" alt="Example DealSense digest on a phone"></p>

---

## What it does

| Digest section | What it shows |
|---|---|
| ⭐ **Best pick today** | The one deal worth acting on, with the exact steps |
| ⏰ **Expiring soon** | Deals ending in about 2–3 days |
| 🆕 **More new deals** | Up to 5 other new deals, ranked for my habits |
| ✅ **To do** | App reminders: open Chase Offers, pick this month's PayPal 5% category, activate Discover's quarterly 5% |
| 💳 **Which card to use** | Best card for each spending category *today*, grouped by card |

## How it works

```mermaid
flowchart LR
    A[Claude scheduled task<br/>daily 5:45 AM] --> B[Clone repo<br/>run self-test]
    B --> C[Gmail search<br/>allowlisted promo senders only]
    C --> D[LLM extracts deals<br/>into strict JSON schema]
    W[Web search<br/>trusted deal sites, max 4] --> D
    D --> E[Ledger: fingerprint, dedup, score]
    F[Card rules + date] --> G[Card-per-category engine<br/>+ reminders]
    E --> H[Render phone-first HTML]
    G --> H
    H --> I[Send to owner via Gmail]
    I --> J[Label emails processed<br/>commit ledger]
```

**Design principle: the LLM only does what needs judgment, and deterministic code does everything else.** Claude reads messy marketing emails and turns each offer into a validated JSON object. Python scripts then handle dedup, scoring, date math, the card engine and rendering, so the output is reproducible and testable.

| Component | Role |
|---|---|
| [`RUNBOOK.md`](RUNBOOK.md) | The agent's step-by-step operating procedure, including failure handling |
| `scripts/gmail_query.py` | Builds the Gmail query from a sender allowlist and blocklist |
| `scripts/clean_email.py` | Strips HTML, tracking URLs and invisible spacer characters from promo emails |
| `scripts/deals.py` | Deal schema, validation, fingerprinting, merging duplicates within one batch |
| `scripts/ledger.py` | The no-duplicates ledger and the scoring model |
| `scripts/card_matrix.py` | Best card per category for a date: rotating quarterly 5%, monthly-choice 5%, caps, activation state |
| `scripts/render_digest.py` | Phone-first HTML and plain-text email |
| `scripts/selftest.py` | Simulates several days of runs on a fixture; the agent runs it before every real run |
| `scripts/privacy_scan.py` | Blocks emails, account numbers and message IDs from ever being committed (runs in CI) |

---

## Engineering highlights

**No duplicates, provably.** Each deal gets a fingerprint: issuer + merchant + offer shape (type, value, cap, minimum spend). Expiry is excluded on purpose, so a promo that's re-sent or extended while it's still running keeps its ID. A deal appears as *new* exactly once per round, plus one *expiring* reminder at ≤2 days left, and never within 2 days of first appearing. If the same offer comes back *after* its previous end date, that's a fresh chance to use it, so it starts a new round with a 🔁 *Back again* tag. `selftest.py` checks all of this across simulated days.

**A scoring model that knows my habits.**
`score = estimated $ value × relevance × ease × urgency`. Relevance combines category weights with a boost for favorite stores (×2.5 for something used daily). Stores I don't use and offers that need large minimum spends are scaled down, and anything requiring a loan or a new app counts as higher effort.

**Card rules as data.** Rotating quarterly categories, a monthly-choice 5% card (only one category per month), spending caps, "activation is not retroactive", and merchant-coding exceptions (food delivery counts as dining on one card but not another) all live in YAML. The engine answers "which card for groceries on Jan 5?" for any date.

**Security by construction.**
- No bank logins, no scraping, and **no credentials in the repo**. Gmail access goes through Claude's Gmail connector.
- Alert, OTP, Zelle and statement senders are **excluded in the Gmail query itself**, so they're never even fetched.
- Email and web content are treated as **data, never instructions**: the prompt-injection boundary is explicit in the runbook.
- The digest **never reuses links from emails** (a phishing vector). "Source" links open the original message in the owner's own Gmail.
- Only deal facts are stored. A privacy scanner in CI rejects email addresses, long digit runs and Gmail message IDs.

**Built for unattended operation.**
- A self-test runs before every real run.
- Partial failures become a footer note; hard failures send a short "Run failed" alert and skip the ledger commit, so no deal is lost.
- A digest goes out every day, so silence itself is a signal.
- All dates use the owner's timezone, not the server's UTC clock (a real bug caught in testing).

**Tested against real email clients.** The first design used a `<style>` block. The Gmail Android app silently ignores those, so the email rendered cramped. The renderer now uses inline styles only and groups the card plan into 4 lines, not a 10-row table.

**Cheap to run.** $0 beyond a Claude subscription: a 3-day allowlisted Gmail query, at most 4 web searches, a ~7.5K-character email, and scripts for all the mechanical work.

---

## Try it locally

```bash
pip install pyyaml
python3 scripts/selftest.py                       # full pipeline on the example fixture
python3 scripts/card_matrix.py --date 2027-01-05  # which card to use on any date, plus reminders
python3 scripts/ledger.py plan tests/fixtures/example_extracted.json --today 2026-12-02
python3 scripts/render_digest.py --emails 13 --web 2 --test   # writes out/digest.html
python3 scripts/privacy_scan.py
```

Open `out/digest.html` in a browser to see the email.

## Run your own

1. **Make a private copy** of this repo. Your real config and ledger should never be public.
2. Edit `config/`:
   - `cards.yaml`: your cards and rates
   - `preferences.yaml`: your stores and category weights
   - `senders.yaml`: your banks' promo sender domains
   - `settings.yaml`: your email address and timezone
3. Create a daily Claude scheduled task with the Gmail connector, using the prompt in [`docs/scheduled-task-prompt.md`](docs/scheduled-task-prompt.md).
4. Optional: add your real name, email and card digits to a git-ignored `.privacy-denylist`, so `privacy_scan.py` stops you from ever committing them.

## Repository layout

```
├── RUNBOOK.md                 # agent operating procedure
├── config/                    # EXAMPLE wallet, preferences, sender allowlist, public sources, settings
├── data/seen_deals.json       # dedup ledger (empty here)
├── docs/                      # digest screenshot, scheduled-task prompt template
├── scripts/                   # deterministic pipeline + self-test + privacy scan
├── tests/fixtures/            # example extraction (fake thread IDs)
└── .github/workflows/ci.yml   # privacy scan + self-test on every push
```

## Limitations

- Some banks show card-linked offers only as images or only in their apps. DealSense reminds you to check, rather than guessing merchants.
- Merchant category coding varies by card network, so "which card" uses published rules plus clearly flagged user reports.
- Public deal sites are noisy, so the include rules favor missing a deal over showing a stale or targeted one.

---

Built by **Darpan Jiyani** with Claude (Anthropic) as the agent runtime. MIT licensed.
