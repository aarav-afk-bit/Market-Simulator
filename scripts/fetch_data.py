"""Build data/prices.csv from free sources (run once on your laptop, then commit the CSV).

    pip install yfinance pandas
    python scripts/fetch_data.py --start 2015-01-01

Equities / index / FX / commodities come from Yahoo Finance. India yields come from
FRED *monthly* series (10Y gov bond, 3M interbank) and are linearly interpolated to
daily - good enough for the curve level, but if you have daily G-sec yields (CCIL /
RBI / investing.com) replace the Y3M and Y10 columns for better realism.
Any column that fails to download is simply omitted and will be synthesised by the app.
"""
import argparse
import io
import urllib.request
from pathlib import Path

import pandas as pd
import yfinance as yf

TICKERS = {
    "NIFTY": "^NSEI", "RELIANCE": "RELIANCE.NS", "TCS": "TCS.NS", "HDFCBANK": "HDFCBANK.NS", "INFY": "INFY.NS",
    "ICICIBANK": "ICICIBANK.NS", "ITC": "ITC.NS", "SBIN": "SBIN.NS", "BHARTIARTL": "BHARTIARTL.NS",
    "LT": "LT.NS", "HINDUNILVR": "HINDUNILVR.NS",
    "USDINR": "USDINR=X", "EURINR": "EURINR=X", "XAUUSD": "GC=F", "XAGUSD": "SI=F", "WTI": "CL=F",
}
FRED = {"Y10": "INDIRLTLT01STM", "Y3M": "IR3TIB01INM156N"}


def fred(series_id):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    raw = urllib.request.urlopen(url, timeout=30).read().decode()
    df = pd.read_csv(io.StringIO(raw))
    s = pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(df.iloc[:, 0]))
    return s.dropna()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "prices.csv"))
    a = ap.parse_args()

    px = yf.download(list(TICKERS.values()), start=a.start, auto_adjust=True, progress=False)["Close"]
    px = px.rename(columns={v: k for k, v in TICKERS.items()})
    px = px.dropna(subset=["NIFTY"]).ffill().bfill()
    px.index = pd.to_datetime(px.index).tz_localize(None)

    for col, sid in FRED.items():
        try:
            m = fred(sid)
            d = m.reindex(m.index.union(px.index)).interpolate(method="time").reindex(px.index).ffill().bfill()
            px[col] = d
        except Exception as e:  # network / format problems -> app falls back to synthetic yields
            print(f"! could not fetch {col} ({sid}): {e}")

    px.index.name = "date"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    px.to_csv(a.out, float_format="%.6f")
    print(f"wrote {a.out}: {len(px)} rows, {px.index[0].date()} -> {px.index[-1].date()}, columns: {', '.join(px.columns)}")


if __name__ == "__main__":
    main()
