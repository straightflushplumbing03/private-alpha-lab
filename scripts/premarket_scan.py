#!/usr/bin/env python3
"""Pre-market research scan, fixed (official prior close + delayed SIP premarket volume).
Paper/research only. No orders. Usage: run_premarket_scan_fixed.py [YYYY-MM-DD]"""
from __future__ import annotations
import json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pandas as pd, requests
from pal.data import alpaca_sip_delayed as sip
from pal.scanner import ScannerConfig, ScannerEngine

DAY = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
import os
UNIVERSE_PATH = Path(os.environ.get("PAL_SCAN_UNIVERSE", "/workspace/private-alpha-lab-results/universe-under20.json"))
CONFIG_PATH = Path(os.environ.get("PAL_SCAN_CONFIG", "/home/box/.config/pal/price20.json"))
OUT = Path(os.environ.get("PAL_SCAN_OUT", "/workspace/private-alpha-lab-results"))
base = json.loads(UNIVERSE_PATH.read_text())["symbols"]
cfg_over = json.loads(CONFIG_PATH.read_text())
lo, hi = cfg_over["price"]["min_price"], cfg_over["price"]["max_price"]

# Broaden: prior session's most-actives (free screener; prior-day data only).
extra, notes = [], {}
try:
    r = requests.get(f"{sip.DATA_HOST}/v1beta1/screener/stocks/most-actives", headers=sip._headers(),
                     params={"by": "volume", "top": 100}, timeout=20)
    r.raise_for_status(); body = r.json()
    notes["most_actives_last_updated"] = body.get("last_updated")
    extra = [m["symbol"] for m in body["most_actives"] if m["symbol"].isalpha() and m["symbol"] not in base]
except Exception as e:
    notes["most_actives_error"] = f"{type(e).__name__}: {e}"
symbols = base + extra
start = (pd.Timestamp(DAY) - pd.tseries.offsets.BDay(6)).strftime("%Y-%m-%d")
chunks = [symbols[i:i+15] for i in range(0, len(symbols), 15)]
def get(ch): return sip.bars(ch, timeframe="1Min", start=f"{start}T08:00:00Z")
frames = {}
with ThreadPoolExecutor(6) as ex:
    for res in ex.map(get, chunks): frames.update(res)
end = sip.delayed_end()
# Official regular-session close = SIP daily bar close (closing auction).
daily = {}
for ch in chunks:
    daily.update(sip.bars(ch, timeframe="1Day", start=start))
for s_, f in list(frames.items()):
    d = daily.get(s_)
    if d is None or not len(d):
        continue
    dmap = dict(zip(pd.to_datetime(d["ts"], utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d"), d["close"]))
    et_date = pd.to_datetime(f["ts"], utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    f = f.copy(); f["official_close"] = et_date.map(dmap).where(et_date < DAY); frames[s_] = f
# price filter for the broadened names uses their last delayed SIP print
keep = {}
for s, f in frames.items():
    if s in base or (len(f) and lo <= float(f["close"].iloc[-1]) <= hi):
        keep[s] = f
config = ScannerConfig.from_env().overridden(cfg_over)
as_of = end.strftime("%Y-%m-%dT%H:%M:%SZ")
scan = ScannerEngine(config).scan(frames=keep, as_of=as_of)
p = scan.to_dict()
p["data_notes"] = {"bar_source": "Alpaca free plan, SIP (consolidated) historical bars, >=16 min delayed",
    "as_of_delayed": as_of, "universe_base": len(base), "universe_added_most_actives": [s for s in keep if s not in base],
    "live_trading": False, **notes}
(OUT / f"premarket-scan-{DAY}-fixed.json").write_text(json.dumps(p, indent=2, default=str))
rows = []
for r in p["results"]:
    s = r.get("snapshot") or {}
    rows.append(dict(sym=r["symbol"], elig=r.get("eligible"), px=s.get("price"), gap=s.get("change_pct"),
        pre_vol=s.get("premarket_volume"), src=s.get("premarket_volume_source"), pc=s.get("prior_close"),
        pcd=s.get("prior_close_date"), rv=s.get("rel_volume"), fl=s.get("float_shares"),
        blk=r.get("blockers"), setups=r.get("setups") or r.get("setup"), score=r.get("score")))
df = pd.DataFrame(rows)
df["absgap"] = df["gap"].abs()
lines = [f"as_of(delayed SIP)={as_of} n={len(df)} eligible={int(df['elig'].fillna(False).sum())} status={p.get('status')}"]
lines.append("--- ELIGIBLE ---"); lines += [str(r) for r in df[df.elig == True].head(10).to_dict("records")]
lines.append("--- TOP |GAP| ---"); lines += [str(r) for r in df.sort_values("absgap", ascending=False).head(15).to_dict("records")]
lines.append("--- TOP GAP UP ---"); lines += [str(r) for r in df.sort_values("gap", ascending=False).head(10).to_dict("records")]
txt = "\n".join(lines); (OUT / f"premarket-scan-{DAY}-fixed-summary.txt").write_text(txt); print(txt)
