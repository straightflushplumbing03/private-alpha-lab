# Contributor notes

## Layout

See `docs/ARCHITECTURE.md`. Keep the module boundaries: the CLI and the API
must both go through `ResearchService`, and the dashboard must only read data
the API exposes.

## Rules

- **No live trading.** Do not add a broker client or order router. The
  `test_safety_invariants.py` guard will fail the build.
- **No secrets in the repo.** Read configuration from the environment.
- **Never delete an experiment.** Failed and no-trade results are data.
- **Keep in-sample and out-of-sample separate.** Label them everywhere.
- **Synthetic data is labelled synthetic.** Never present it as real.

## Adding a strategy

Add a `StrategySpec` to `pal/strategies/library.py`. Its `required_features`
must name features that exist in the registry (`pal/features`). The registry
assigns a version automatically; you do not manage versions by hand.

## Adding a feature

Add a function to `pal/features/__init__.py`, register it in `ALL_FEATURES`,
and put it in a `FEATURE_GROUPS` bucket. Add a test that confirms it is
look-ahead free (truncate the frame and check earlier values do not change).

## Adding a data adapter

Subclass `pal.data.base.Adapter`, return a `MarketData` with a populated
`Provenance`, and register it in `get_adapter`. Set honest `license` and
`limitations` strings.

## Style

- Standard library first; numpy/pandas where they earn their place.
- Tests use real databases and real data paths, not mocks.
- Keep functions small and give them one job.

## Running checks

```bash
python -m pytest tests/ -q
python scripts/smoke_test.py
```
