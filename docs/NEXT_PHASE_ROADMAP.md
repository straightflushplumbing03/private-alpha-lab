# Private Alpha Lab — Next Phase Roadmap

**Audit date:** 2026-11-13
**Companion to:** `CURRENT_STATUS.md`, `REMAINING_WORK.md`,
`DATA_REQUIREMENTS.md`.

The brief's priority order is explicit: **reliable historical and live
market-data infrastructure first, then strategy validation, then continuous
paper trading.** This roadmap follows that order and stays inside the existing
research-first architecture. No live order routing is added at any phase.

Each phase lists: goal, concrete deliverables, the acceptance evidence (a test or
command, not a promise), and its blockers.

---

## Immediate (this week) — close out Phase 2 and repair the audit's findings

**Goal:** land the already-built Phase 2 foundation and remove two small
correctness gaps.

1. **Merge PR #5** (`pal/phase2-data-foundation`, CI green, mergeable).
   - Acceptance: `Main` contains `bcb7219`; CI run on `Main` is green.
   - Owner action: review and merge (agents do not merge).
2. **Merge the audit fixes** (this audit's branch): the `validated()`
   robustness-disqualification fix and the robustness-holdout-isolation fix, with
   their two regression tests.
   - Acceptance: `pytest tests/ -q` → **240 passed**; both new tests fail on
     pre-fix code (already demonstrated).
3. **Fix the dangling test reference**: add `tests/test_edgar_live.py` (marked
   `live`, network-gated) or remove the reference in `tests/test_universe_pit.py`.

**Blockers:** none. This is pure land-the-work.

---

## Phase A — Historical data foundation (highest priority)

**Goal:** make every backtest run on point-in-time, survivorship-honest data.

1. **Point-in-time universe loader for real files.** The mechanism exists
   (`pal/data/universe.py`, `pal universe --load-csv`). Add: a documented CSV/JSON
   schema, a validator for gaps/overlaps, and a loader for a real membership file
   the owner supplies.
   - Acceptance: `pal universe --load-csv <file>` loads a multi-symbol,
     multi-window file; `as_of()` returns the correct constituents; a new test
     covers a ticker reused across windows.
   - Blocked by: **a real membership file** (owner).
2. **Delisted / inactive price adapter.** Add an adapter interface for a
   delisted-price source; wire provenance + licensing like every other adapter.
   - Acceptance: ingesting a delisted symbol yields real OHLCV with `source` and
     `license` recorded; the adapter refuses and records a failure when the
     source is unreachable (no fabrication).
   - Blocked by: **a paid source** (Polygon/EODHD) or an operator CSV export.
3. **Point-in-time float ingestion.** Replace the smeared current float with a
   dated shares-outstanding series; keep the current-value fallback but label it.
   - Acceptance: a `float_pit` feature that is causal (no look-ahead) and passes
     `pal lookahead`.
   - Blocked by: **a PIT fundamentals source** (FMP/Polygon) or operator CSV.
4. **Exchange calendar.** Adopt the open-source `exchange_calendars` package to
   replace the hardcoded holiday list.
   - Acceptance: session counts match the package for a sampled date range;
     `tests/test_intraday.py` still green.
   - Blocked by: nothing (free dependency).
5. **Futures per-contract ingestion + licensed roll calendar.**
   - Acceptance: `pal continuous` builds a series from source-fetched
     per-contract data (not just CSVs); roll dates come from a licensed calendar
     or are clearly labelled approximate.
   - Blocked by: **Databento / CME DataMine** for per-contract data.

---

## Phase B — Live data and continuous paper trading

**Goal:** make "continuous" actually continuous, still with no order routing.

1. **A live (or delayed) bar feed adapter** that yields bars on a schedule.
   - Acceptance: `ForwardObserver.observe()` is driven by a long-running loop
     that polls a feed and persists observations as they arrive.
2. **A scheduler / runner** (`pal daemon` or a systemd/timer unit) that runs the
   forward observer and a nightly data refresh.
   - Acceptance: the runner survives a restart, resumes from the last stored
     observation, and logs each cycle.
3. **Stop-loss / take-profit / max-hold in the forward observer**, matching the
   replay simulator's exit logic.
   - Acceptance: new tests assert the forward path applies the same exits as the
     replay path on identical inputs.
4. **Data-quality monitoring on live ingests** (staleness, gaps, spike detection)
   surfaced on the dashboard.
   - Acceptance: a deliberately corrupted live feed is flagged, not stored
     silently.

**Blockers:** a live/delayed feed (free intraday is capped; a paid feed removes
the cap). The scheduler and exit logic are unblocked and can be built now.

---

## Phase C — Strategy validation and ranking hardening

**Goal:** turn the (already strong) validation stack into a defensible research
program, and fix the remaining search-breadth limits.

1. **Broaden the discovery search** beyond feature pairs: allow triples with a
   hard multiple-testing budget, so `max_features` means what it says.
   - Acceptance: a campaign can run triples; Bonferroni/DSR adjust for the larger
     trial count; runtime stays bounded.
2. **Per-fold parameter re-fitting** in walk-forward (currently stability-only).
   - Acceptance: folds re-fit on the train window and evaluate on the next
     window; a test shows a re-fit changes fold parameters.
3. **A "research record" export** — one file per campaign with the full evidence
   chain (data provenance, split, costs, metrics, OOS, robustness, holdout).
   - Acceptance: export round-trips and is reproducible from `data/` artifacts.
4. **News/catalyst feature** once a source exists (Phase A/B dependency).
   - Acceptance: a timestamped catalyst feature passes the look-ahead audit and
     is tested against a synthetic catalyst series.

**Blockers:** item 4 needs a news source. Items 1–3 are unblocked.

---

## Phase D — Small-cap and futures research programs (data-dependent)

**Goal:** run the stated universes end to end *on honest data*.

1. **Small-cap program**: price $0.50–$5, float < 25M, rel-vol ≥ 2x, premarket
   ≥ 1M, news catalysts. Requires Phase A items 1–3 and a news source.
2. **Large-cap program**: the alternative-opportunity research, runnable today on
   free data (already demonstrated on SPY).
3. **Futures program**: MNQ/MES/NQ/ES, intraday and swing studied separately.
   Intraday needs Phase A item 5; swing runs today on continuous data.

**Blockers:** all depend on Phase A data. The large-cap program is unblocked.

---

## Standing rules (unchanged, non-negotiable)

- **Never add live order routing.** No broker SDK, no order router, no enabling
  switch. `assert_research_only()` must keep passing.
- **Never claim a strategy is profitable without independent, out-of-sample
  evidence.** Report failures; keep every experiment.
- **No paid data or service without explicit owner approval.**
- **Never commit secrets.** `.env*` stays ignored; keys live in the environment.
- **Never touch the plumbing repositories or infrastructure.**
- Branch + PR only; the owner reviews and merges.

---

## Recommended single next milestone

**Phase A, item 1: real point-in-time universe data.**

It is the highest-leverage step. The mechanism is already built and tested; the
only missing input is a real membership file. Until a PIT universe is loaded,
every small-cap result is survivorship-biased and no result should be trusted —
so this unlocks the *credibility* of the entire research program, and it needs no
purchase, only an owner-supplied file.

If the owner also approves a small paid budget, **Phase A items 2–3 (delisted
prices + PIT float)** are the next-highest-value additions, because they are what
the stated small-cap universe actually requires.
