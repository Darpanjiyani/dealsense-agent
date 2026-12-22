# DealSense

[![CI](https://github.com/Darpanjiyani/dealsense-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Darpanjiyani/dealsense-agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**A personal AI agent that reads my credit card and bank promo emails every morning, removes everything I've already seen, picks the single best deal for my habits, and emails me one short digest. It never logs in to a bank.**

> This public repo uses **example data only**: a sample wallet, fake email thread IDs and a placeholder address. My real configuration and deal history live in a private copy.

<p align="center"><img src="docs/digest-example.png" width="360" alt="Example DealSense digest on a phone"></p>

---

## The problem

Card rewards are worth real money, but they're spread across four banks and buried in marketing email:

- **Too much noise.** About 40 promo emails a month, mixed with card-application ads, surveys and re-sends. The one offer worth using is easy to miss.
- **Deadlines and activations slip by.** Rotating quarterly 5% categories have to be activated (and activation isn't retroactive). One card makes you pick a 5% category each month. Card-linked offers expire. Miss the date and the reward is gone.
- **The same deal arrives again and again.** Banks re-send and extend promos, so reading every email means seeing the same offer five times.
- **"Which card should I use today?" keeps changing.** The answer depends on this quarter's categories, this month's pick, spending caps and how each network codes a merchant. It's hard to keep in your head.
- **The obvious fixes are risky.** Aggregator apps want bank logins, and scraping bank sites breaks their terms. Letting an LLM read email raises its own problems: prompt injection hidden in emails, phishing links, and answers that change from day to day.

## The solution at a glance

DealSense runs automatically every day at 5:45 AM. Using only the Gmail connector (no bank credentials), it reads promo emails from an allowlist of senders, checks a few trusted public deal sites, and sends **one phone-friendly digest** that takes about 30 seconds to read:

| Digest section | What it shows |
|---|---|
| ⭐ **Best pick today** | The one deal worth acting on, with the exact steps |
| ⏰ **Expiring soon** | Deals ending in about 2–3 days |
| 🆕 **More new deals** | Up to 5 other new deals, ranked for my habits |
| ✅ **To do** | App reminders: open Chase Offers, pick this month's PayPal 5% category, activate Discover's quarterly 5% |
| 💳 **Which card to use** | Best card for each spending category *today*, grouped by card |

A digest goes out **every day, even with no new deals**, so a missing email means something broke.

## Architecture

**Design principle: the LLM only does what needs judgment, and deterministic code does everything else.** Claude reads messy marketing emails and turns each offer into a validated JSON object. Python scripts then handle dedup, scoring, date math, the card engine and rendering, so the output is reproducible and testable.

```mermaid
flowchart LR
    T[Claude scheduled task<br/>daily 5:45 AM] --> ST[selftest.py<br/>validate_config.py]
    ST -.->|fails| FA[Failure alert email<br/>ledger not committed]
    ST -->|passes| Q[gmail_query.py<br/>sender allowlist + blocklist]

    subgraph Sources["Sources (read-only)"]
        GM[(Gmail<br/>promo senders only)]
        WEB[(Trusted deal sites<br/>max 4 web searches)]
    end
    Q --> GM

    subgraph LLM["Claude: judgment only"]
        EX[Extract each offer<br/>into strict JSON schema]
    end

    subgraph Code["Deterministic Python"]
        CL[clean_email.py<br/>strip HTML + trackers]
        V[deals.py<br/>validate, fingerprint, merge]
        L[ledger.py<br/>dedup, rounds, score]
        CFG[(config/*.yaml<br/>cards, preferences)]
        CM[card_matrix.py<br/>card per category + reminders]
        R[render_digest.py<br/>inline-styled HTML + text]
        SD[(data/seen_deals.json)]
    end

    GM --> CL --> EX
    WEB --> EX
    EX --> V --> L
    L <--> SD
    CFG --> L
    CFG --> CM
    L --> R
    CM --> R
    R --> SEND[Gmail send<br/>owner only]
    SEND --> WRAP[Label emails processed<br/>commit + push ledger]
```

## How it's implemented

The daily run is a **Claude scheduled task** that clones the repo and follows [`RUNBOOK.md`](RUNBOOK.md) from top to bottom. The runbook is the agent's operating procedure: its hard rules, eight numbered steps and failure handling.

| Step | What happens | Code |
|---|---|---|
| 0 | **Self-test.** Run the whole pipeline on a saved fixture across several simulated days. If it fails, send an alert instead of a digest. | [`selftest.py`](scripts/selftest.py) |
| 1 | **Config check.** Sanity-check the YAML, including a guard against card or account numbers. | [`validate_config.py`](scripts/validate_config.py) |
| 2 | **Find promo emails.** Build the Gmail query from the sender allowlist and blocklist, limited to the last 3 days and excluding emails already labelled processed. | [`gmail_query.py`](scripts/gmail_query.py) |
| 3 | **Extract deals.** Clean heavy HTML emails, then Claude writes one JSON object per offer (`kind`, `value_type`, `expires`, `card`, `friction`, `fits`…). The schema is validated and errors are fixed before moving on. | [`clean_email.py`](scripts/clean_email.py), [`deals.py`](scripts/deals.py) |
| 4 | **Public sources + card table.** Up to 4 web searches on allowed sites. A result is kept only if it passes every include rule. Near the end of a quarter, next quarter's categories are checked and marked verified only when 2 sources agree. | [`public_sources.yaml`](config/public_sources.yaml), [`card_matrix.py`](scripts/card_matrix.py) |
| 5 | **Dedup and score.** Fingerprint each deal, decide new / expiring / back-again / already-shown, score and rank, update the ledger. | [`ledger.py`](scripts/ledger.py) |
| 6 | **Render and send.** Phone-first HTML plus a plain-text version and subject line, sent only to the owner. | [`render_digest.py`](scripts/render_digest.py) |
| 7 | **Wrap up.** Label every email as processed, then commit and push the ledger as the run's audit record (`run YYYY-MM-DD: N new, M expiring, K emails`). | |

A separate [`privacy_scan.py`](scripts/privacy_scan.py) runs in CI on every push, together with the self-test.

## Design decisions and trade-offs

**No duplicates, provably.** Each deal gets a fingerprint: issuer + merchant + offer shape (type, value, cap, minimum spend).
- Expiry is left out of the fingerprint on purpose, so a promo that's re-sent or extended while it's still running keeps its ID.
- A deal appears as *new* exactly once per round. It gets one *expiring* reminder at ≤2 days left, never within 2 days of first appearing.
- If the same offer comes back *after* its previous end date, that's a fresh chance to use it, so it starts a new round with a 🔁 *Back again* tag.
- Ledger records retire automatically: 30 days after last seen for undated deals, 120 days after expiry for dated ones. That keeps the ledger small while still recognising offers that return.
- `selftest.py` checks all of this across simulated days.

**A scoring model that knows my habits.**
`score = estimated $ value × relevance × ease × urgency`
- **Value:** a fixed reward at face value, a capped percent-back offer at its cap, and an uncapped percent-back offer as a percent of a typical $50 purchase.
- **Relevance:** category weights, with a boost for favorite stores (×2.5 for something used daily). Stores I don't use and offers that need large minimum spends are scaled down.
- **Ease:** anything requiring a loan, a new account or another app counts as high effort (×0.5).
- **Urgency:** ×1.3 when ≤3 days are left, ×1.1 when ≤7.

**Card rules as data.** These all live in YAML:
- rotating quarterly categories
- a monthly-choice 5% card (only one category per month)
- spending caps
- "activation is not retroactive"
- merchant-coding exceptions (food delivery counts as dining on one card but not another)

The engine answers "which card for groceries on Jan 5?" for any date, and adding a new card means editing config, not code.

**Security by construction.**
- No bank logins, no scraping, and **no credentials in the repo**. Gmail access goes through Claude's Gmail connector.
- Alert, OTP, Zelle and statement senders are **excluded in the Gmail query itself**, so they're never even fetched.
- **Shopping-rewards offers:** Capital One Shopping "spend $X, get $Y" offers are ranked by how much of the spend they pay back, merged one per store, and capped at 3 a day. Big purchases rank low unless they're on your planned-purchases list.
- **Merchant promos too:** Uber rides and Uber Eats promos are read from three exact sender addresses, not the whole uber.com domain. Job-application and receipt senders are blocked, and any receipt that slips through is skipped without extracting anything.
- Email and web content are treated as **data, never instructions**. The prompt-injection boundary is written into the runbook's hard rules.
- The digest **never reuses links from emails** (a phishing vector). "Source" links open the original message in the owner's own Gmail.
- Only deal facts are stored. A privacy scanner in CI rejects email addresses, long digit runs and Gmail message IDs.

**Built for unattended operation.**
- A self-test runs before every real run.
- Partial failures become a footer note. Hard failures send a short "Run failed" alert and skip the ledger commit, so no deal is lost.
- A digest goes out every day, so silence itself is a signal.
- All dates use the owner's timezone, not the server's UTC clock (a real bug caught in testing).

**Tested against real email clients.** The first design used a `<style>` block. The Gmail Android app silently ignores those, so the email rendered cramped. The renderer now uses inline styles only and groups the card plan into 4 lines, not a 10-row table.

**Trade-offs I accepted:**
- **Precision over recall on public deal sites.** The include rules (recent, still active, tied to my cards or stores, not a signup bonus) mean some real deals get dropped. A stale or targeted deal in the digest would cost more trust than a missed one.
- **Reminders instead of guesses.** Some banks show merchant offers only as images. DealSense records an "open the app" reminder rather than letting the LLM guess merchants.
- **Self-reported activation state.** DealSense knows a quarter is activated only when told. Automating that would mean logging in to the bank, which the design rules out.

## Results

- **About 40 promo emails a month become one 30-second read**, delivered at 5:45 AM every day.
- **Cheap to run:** $0 beyond a Claude subscription. Each run uses a 3-day allowlisted Gmail query, at most 4 web searches and a ~7.5K-character email, and scripts do all the mechanical work.
- **Every run leaves an audit trail:** a commit with counts of new deals, expiring deals and emails read.

## Tech stack

Claude (scheduled task + Gmail connector + web search) · Python 3.12 · PyYAML · Gmail · GitHub Actions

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
