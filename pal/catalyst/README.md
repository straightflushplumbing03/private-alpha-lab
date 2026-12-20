# Catalyst detection

`pal.catalyst` reports corporate events for one or more tickers over a time
window. It does not invent events. Every catalyst carries the source, a source
URL (and the EDGAR accession, when the source is a filing), the raw evidence
text, the source's original timestamp, and a UTC timestamp. If a source fails
or has nothing, that source contributes zero catalysts and the failure or the
empty result is in the response.

```bash
python -m pal.cli catalysts --ticker ABCD --start 2024-03-01 --end 2024-04-01
```

```python
from pal.catalyst import get_catalysts
result = get_catalysts(["ABCD"], start="2024-03-01", end="2024-04-01")
```

The HTTP route is `GET /api/catalysts?ticker=ABCD&start=2024-03-01&end=2024-04-01`
(authenticated, same as the other API routes).

Pass `sources=` to `get_catalysts` to run offline. The default sources open the
network.

## Sources

| Source | Name | What it is | Timestamp used |
|---|---|---|---|
| SEC EDGAR | `sec_edgar` | Submissions JSON, plus older submission shards when the window starts before the recent set. Filing text is fetched only to refine a subtype. | `acceptanceDateTime` |
| Yahoo headlines | `yfinance_news` | Recent headlines from an injectable `yfinance` module. Not a historical archive. | provider publish time |
| Nasdaq halts | `nasdaq_halts` | Public RSS `nasdaqtrader.com/rss.aspx?feed=tradehalts` | `HaltDate` + `HaltTime`, read as `America/New_York` |
| NYSE halts | `nyse_halts` | Public JSON `nyse.com/api/trade-halts/current` | `formatedHaltDate` + `formatedHaltTime`, read as `America/New_York` |
| Alpaca news | `alpaca_news` | Free Benzinga headlines from `data.alpaca.markets`. Added only when both Alpaca keys are set. | `created_at` |
| Finnhub news | `finnhub_news` | Free-tier company news. Added only when `FINNHUB_API_KEY` is set. | Unix `datetime` |

EDGAR requests go through `EdgarUniverseSource` (declared User-Agent, at most
about 8 requests/second). Set `PAL_SEC_USER_AGENT` (or `EDGAR_USER_AGENT`) to a
descriptive contact string before scanning at any volume. The default agent is
only suitable for light use.

There is no free historical halt archive and no free NYSE feed other than the
current list above. A halt that is still on that list days later is returned
and flagged stale.

## Classification

Confirmed means a primary source: an SEC filing, an exchange halt notice, or a
company wire (Business Wire, PR Newswire, GlobeNewswire, Accesswire, Newsfile,
Cision) whose headline does not hedge.

Speculation means the headline contains a hedge: reportedly, considering,
exploring, sources say, in talks, rumor, mulling, weighing, eyeing, said to,
may, might, could. `May 15` / `May 2024` are dates, not the modal verb. Hedges
are judged on headlines only. Filing text says "may" as boilerplate and stays
confirmed.

Unverified means a headline with no hedge and no primary source.

A news item inside the corroboration window (default 5 days) of a filing or
halt of the same family is folded into that record. The filing or halt keeps
the type, the evidence, and the timestamp. The headline is listed under
`corroborating`. A speculative headline does not downgrade a filing.

### What is emitted

Form or 8-K item, with no extra guess:

| Evidence | Type |
|---|---|
| S-1, F-1 | `offering.registration` |
| S-3, F-3 and the ASR/MEF variants | `offering.shelf` |
| 424B5 | `offering.shelf_takedown`, refined by the phrases below |
| 424B4 | `offering.final_prospectus`, or `offering.underwritten` when the text says so |
| 424B1/2/3 | `offering.prospectus_supplement` |
| 424B7 | `offering.resale` |
| POS AM | `offering.post_effective_amendment`, or `offering.atm` when the text says so |
| EFFECT | `offering.effective` |
| S-8 | `dilution.s8` |
| S-4, F-4, DEFM14A | `ma` |
| 8-K item 2.01 | `ma` |
| 8-K item 2.02 | `earnings` |
| 8-K item 2.03 | `dilution.financial_obligation`, or `dilution.convertible` when the text says so |
| 8-K item 3.01, Form 25 | `delisting` |
| 8-K item 3.02 | `offering.unregistered`, or `offering.pipe` / `offering.private_placement` when the text says so |
| 8-K item 5.02 | `management_change` |
| Form 4 non-derivative transaction code P, positive shares/price, direct ownership | `insider.open_market_purchase` |

Form 4 is parsed from its original XML. Option exercises (code M), awards,
indirect ownership, missing prices and zero-share rows do not qualify. SEC code
P means **open-market or private purchase**; the parser does not claim it can
distinguish the two. Each event retains the reporting owner, transaction date,
shares, price, accession and source URL in structured details.

`pal.catalyst.insider.cluster_insider_purchases` groups Form 4 events when at
least two distinct reporting owners and two distinct accessions show direct
code-P purchases within the configured date window and price tolerance. A
cluster is an alert for review, not proof of exchange-market buying or a buy
recommendation.

Phrases, and only on 8-K, 424B, POS AM, or a headline. A shelf registration is
not retyped from its own boilerplate:

| Phrase | Type |
|---|---|
| at-the-market / ATM offering | `offering.atm` |
| registered direct | `offering.registered_direct` |
| underwritten offering / underwriting agreement | `offering.underwritten` |
| PIPE / private investment in public equity | `offering.pipe` |
| private placement | `offering.private_placement` |
| warrants to purchase, pre-funded warrants | `dilution.warrant` |
| convertible note / debenture / preferred | `dilution.convertible` |
| increase in authorized shares | `dilution.share_authorization` |
| reverse stock split / reverse split | `reverse_split` |
| FDA approval / clearance / complete response letter (8-K or headline) | `fda` |
| trading halt / halted, trading resumed | `halt`, `resumption` |

An 8-K whose only items are 1.01, 3.03, 5.03, 7.01, or 8.01 is emitted only
when the text matches one of those phrases. Otherwise it is a rejection
(`insufficient_evidence`), not a catalyst. A 10-K or other form with no rule
is ignored. Form 4 is handled only by the narrow transaction-code-P rule above.

## Timestamps

- Normalized to timezone-aware UTC. The original string is `event_time_raw`.
- SEC acceptance time wins over a headline's publish time when the two are merged.
- Missing, unparseable, more than 10 minutes in the future, or before 1994
  (filings) / 1990 (news and halts) are rejected and listed under `rejections`.
- A date with no clock is kept and flagged `date_only`. It is not treated as
  an exact acceptance time.
- A naive clock time is kept and flagged `assumed_utc`.
- `stale` is set when the event is older than `PAL_CATALYST_FRESHNESS_HOURS`
  (default 72). Stale events are still returned.
- `rereported` is set when a later sighting (a repeated headline, or a halt
  list generated long after the halt) is more than one freshness window after
  the event.

Distinct accessions are never merged. Two filings are two events.

## CatalystEvent conversion

`get_catalyst_events` runs the detector and returns
`pal.contracts.CatalystEvent` rows. The setup ranker accepts only that type.
Pass `eight_k_only=True` to keep 8-K and 8-K/A filings. 8-K-only coverage is
enough for an A+ check for now; other forms, headlines, and halts stay
available when the flag is off.

`source_published_at_utc` is the detector's event time. `first_seen_at_utc`
is `checked_at` (the query clock when `checked_at` is omitted). It is not
rewritten to an earlier acceptance time. `event_id` and `content_hash` are
SHA-256 of the source identity and the stored evidence, so they do not change
when the same filing is observed again.

`verified` is true only for a confirmed SEC filing or exchange halt whose
clock is `acceptance` or `exchange`. Speculation, unverified headlines,
publish-time wires, date-only times, and naive clocks stay unverified.

`promotional` is true when the title or evidence says the item is a paid or
stock promotion. It is false for an SEC or exchange record, and for a company
wire, when that wording is absent. Any other source is promotional, so an
unknown publisher cannot count toward A+.

`confidence` is 0.90 / 0.75 for a confirmed event with / without corroboration,
0.45 / 0.30 for unverified, and 0.35 / 0.20 for speculation.

An A+ setup still has to clear the ranker itself: verified, not promotional,
and `usable_at(as_of)`.

## Limitations

- EDGAR's recent submissions object holds about the latest 1,000 filings.
  Older shards are requested when the window needs them. A shard that fails is
  reported; nothing is filled in for it.
- Subtypes that depend on a phrase are missed when the filing says the same
  thing in different words, and they are missed when the text fetch fails. The
  form-level type is kept in that case. The form-level type is not a guess:
  a 424B5 is a prospectus supplement.
- Only the first 120,000 characters of visible filing text are read.
- yfinance headlines are recent, unofficial, and not licensed for
  redistribution. Their clock is the publish time, which is not the event time
  unless a filing is attached.
- Halt times are Eastern by observation of the live feeds (2026-11-15), not by
  a zone field in the payload. The evidence records `halt_time_zone=America/New_York`.
- The NYSE document spells the fields `formatedHaltDate` and
  `formatedHaltTime`. That spelling is the one the parser reads.
- No paid news vendor is called. Historical headline research still needs one.
