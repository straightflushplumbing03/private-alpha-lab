# QQQ options: data limitations

- No historical option chain archive is available from any free source, so a historical option backtest cannot be run here.
- The current snapshot's bid and ask are mostly zero; a zero bid or zero ask is recorded as unquotable and is never filled.
- Open interest is frequently zero in the free snapshot, so contract liquidity cannot be confirmed from it.
- Implied volatility from the free snapshot is frequently a placeholder (0.00001), so it is not used as a filter input.
- Per-contract historical greeks (delta, gamma, theta, vega) are not available; greeks are not fabricated.
- Intraday option bid/ask time series do not exist here; quote staleness can only be judged from the last-trade timestamp of a single snapshot.

## What this means for any claim

Because option quotes are missing, this engine can say whether the three
momentum setups have directional skill on the underlying. It cannot say
whether buying calls or puts on those setups makes money, because the
premium paid and the price received are unknown. Any figure presented as an
option return here would be fabricated, so none is presented.
