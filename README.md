# Market Simulator

A multi-asset trading contest in the browser: **equities, government bonds / T-bills, futures & options, currencies and commodities**, one shared live market for every contestant, live leaderboard, and an admin console to start/pause the clock and publish news shocks. Python (FastAPI) backend + plain HTML/JS frontend - contestants only need the link.

## Run it locally

```bash
python -m venv .venv && .venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
set ADMIN_TOKEN=my-secret                              # PowerShell: $env:ADMIN_TOKEN="my-secret"
python -m uvicorn app.main:app --reload
```

* Trading screen: http://localhost:8000
* Admin console: http://localhost:8000/admin (enter `ADMIN_TOKEN`, press **Start**)
* Other laptops on the same Wi-Fi: run with `--host 0.0.0.0` and share `http://<your-ip>:8000`.
* Tests: `pip install pytest httpx && pytest -q`

## Easiest + most stable way to run it

Double-click **`run.bat`** (or `powershell -ExecutionPolicy Bypass -File run.ps1`). It starts the server and the public tunnel, prints the link (also saved in `public-link.txt`), keeps the laptop awake, and **automatically restarts** either one if it crashes or stops answering. Options: `-Token my-secret`, `-NoTunnel` (LAN only), `-Port 8000`. Stop it with Ctrl+C or by closing the window.

Tips for a smooth contest: plug the laptop into power; if everyone is on the same Wi-Fi, give them `http://<your-ip>:8000` instead of the tunnel (lower lag); use a phone hotspot if the venue Wi-Fi blocks the tunnel; if the tunnel restarts the link changes, so re-share it (or deploy to Vercel for a fixed link).

## Share one link (contestants don't download anything)

Contestants only ever open a web address. Two ways to get one:

* **Quick, from your own laptop (no account needed)** - while the server is running, in a second terminal:
  `winget install Cloudflare.cloudflared` (once), then `cloudflared tunnel --url http://localhost:8000`.
  It prints a public `https://<random>.trycloudflare.com` link - send that to everyone. The link works while your laptop is on, awake and online; it changes each time you restart the tunnel.
* **Permanent, laptop-independent** - deploy to Vercel (next section) and share the Vercel URL.

## Starting capital

Every contestant gets the same virtual capital (default ₹1 crore) to spread across stocks, ETFs, bonds, futures, options, FX and commodities. Change it on `/admin` > *Starting capital per contestant* (or set `START_CASH` as the default). It is locked once anyone has traded - press **Reset contest** first (users are kept). Futures and short options need margin from that capital, and orders that would breach it are rejected. The Portfolio tab shows how each person's capital is split between cash and each asset class, plus their futures exposure.

## Concentration limit (30%)

No contestant may hold more than **30% of their net worth in a single asset**. "Asset" means the underlying: a stock together with its futures and options, an ETF together with the index/commodity it tracks (Nifty ETF + Nifty futures + Nifty options), or one bond issue. Exposure is measured as market value (cash instruments), notional (futures) and delta-adjusted notional (options), **netted**, so a short future legitimately hedges a long stock. Orders that would push an asset above the limit are rejected unless they reduce it; positions that drift above 30% after a rally are not force-sold but can't be added to. Change the limit on `/admin` (100 = off) or via `MAX_CONCENTRATION`. The Portfolio tab shows each contestant's largest exposures against the limit.

## Automatic news

The market now generates its own news - no admin action needed. About 2-3 stories a day appear in the **News** tab and move prices (stocks, sectors, the index, USD/INR, EUR/INR, gold, silver, crude and RBI rate moves). Direction is random but **tilted by recent momentum** (3-day z-score of that asset: a rising market is more likely to get good news, with ~15-85% bounds so reversals still happen), and the size scales with that asset's own volatility. Stories are a pure function of the seed and the clock, so everyone sees the same ones at the same time and nothing extra is stored.

* `AUTO_NEWS=0` turns it off; `NEWS_RATE` (default 0.3 per slot) and `NEWS_SLOT_TICKS` (default 45) control how often.
* You can still publish your own stories from `/admin` on top of the automatic ones.

## Real historical data

Out of the box the app uses a built-in **synthetic** market (fat-tailed, volatility-clustering, correlated) and shows a banner saying so. To replay real history:

```bash
pip install yfinance pandas
python scripts/fetch_data.py --start 2015-01-01      # writes data/prices.csv
```

Set `REPLAY_START_DATE` (e.g. `2020-02-03`, the COVID crash) to choose which period the contest replays. Notes:
* Nifty, 10 NSE stocks, USD/INR, EUR/INR, gold, silver, WTI come from Yahoo Finance.
* India 10Y / 3M yields come from FRED **monthly** series, interpolated - replace the `Y10`/`Y3M` columns with daily G-sec yields if you have them. Missing columns are synthesised automatically.
* Contestants can't see the future, but you can: the replay is public history, so pick a period nobody has memorised, or keep `REPLAY_START_DATE` secret.

## Technical & fundamental analysis

Select any stock, ETF, future, index, FX/commodity or bond and the **Analysis** card (right column) shows:

* **Technical** - SMA 20/50/200, EMA 12/26, RSI, MACD, Bollinger Bands, ATR, Stochastic, ROC, 20-day high/low, volatility, a Buy/Neutral/Sell score and returns/52-week range. Bonds are analysed on their *yield* (a rising yield is bearish for the price).
* **Fundamental** - P/E, P/B, yields, ROE, margins, growth, debt/equity, quality checklist and Cheap/Fair/Expensive vs sector peers (stocks); basis, curve slope, rate differential and z-scores (FX/commodities); YTM, duration, convexity, DV01 (bonds).
* **Daily chart** - close with SMA20/50 and Bollinger Bands, plus an RSI panel.
* The Market table also gets RSI, trend vs SMA50, P/E and rating columns.

Indicators use daily closes: real history before the contest plus each completed contest day (news shocks included) plus the live bar. They never see future prices.
Per-share fundamentals are **illustrative**; override them with `data/fundamentals.csv` (columns: symbol,eps,bvps,dps,shares_cr,roe,debt_equity,net_margin,op_margin,rev_growth). P/E, P/B and yields still move live with the simulated price.

## Deploy to Vercel (contestants click a link)

Vercel runs Python as *stateless* serverless functions, so the shared state (users, trades, news, clock) lives in an external Postgres database (free: **Supabase** or **Neon**). Everything else is already configured (`vercel.json`, `api/index.py`, region `bom1` = Mumbai).

**Easiest:** create the free database, then double-click **`deploy.bat`**. It logs you in to Vercel, asks for the database URL (hidden), sets `DATABASE_URL`, `ADMIN_TOKEN` and `SIM_SEED`, deploys to production and saves the link + admin password in `vercel-link.txt`.

1. Database: Supabase > New project (region **Mumbai / ap-south-1**) > Connect > *Transaction pooler* URI. (Neon: pooled string; then change `regions` in `vercel.json` to `sin1` if the DB is in Singapore.)
2. Run `deploy.bat`, paste the URL when asked.
3. Open `<your-app>.vercel.app/admin`, press **Start**, share the root link.

Manual route: `npx vercel --prod`, and set `DATABASE_URL`, `ADMIN_TOKEN` (and optionally `CONTEST_DAYS`, `SEC_PER_TICK`, `REPLAY_START_DATE`, `START_CASH`, `SIM_SEED`) in Vercel > Settings > Environment Variables. To redeploy after code changes, run `npx vercel --prod` again.

Keep the function region next to the database (every request makes a few queries). Do **not** use the SQLite fallback on Vercel: every function instance gets its own empty `/tmp` database. Vercel's free Hobby plan has monthly invocation/CPU limits; a few hundred contestants for a couple of hours is fine, but for a bigger or longer event use Pro. If visitors hit a Vercel login wall, turn off *Deployment Protection* for the project.

## How it works

* **Deterministic engine** - each day replays the real close-to-close move; the path *inside* the day is a Brownian bridge whose volatility follows that asset's EWMA realised vol, so intraday behaviour inherits real volatility clustering. Prices are a pure function of `(seed, symbol, tick)`, so every serverless instance agrees without shared memory.
* **Clock** - 1 tick = 1 simulated minute, 375 ticks per trading day. `SEC_PER_TICK=0.2` → 75 s per day (a 30-day contest ≈ 38 min). Admin can pause, change speed, jump to a day.
* **Bonds** - two-factor curve (3M and 10Y replayed) with a concave Nelson-Siegel-style shape; semi-annual coupons paid to cash, T-bills redeem at par; duration, convexity and DV01 shown. 1 lot = ₹10,000 face.
* **Futures** - cost-of-carry fair value (index/stock dividend yield, USD/EUR rates for FX, storage/convenience for gold, silver, crude), margin per contract, marked to market, cash-settled at expiry. Two nearest "monthly" (21-day) expiries listed.
* **Options** - European options on NIFTY, RELIANCE, TCS priced with Black-76 on the forward; implied vol = realised vol + premium, with a skew and a spike after news that decays over ~3 days; Greeks shown; short options require margin; cash-settled.
* **Currencies & commodities** - USD/INR, EUR/INR, gold, silver, crude futures (INR-denominated, built from the dollar series × USD/INR so correlations are real) plus gold/silver ETFs.
* **Execution** - market orders fill at bid/ask plus size-dependent impact; brokerage fees apply. Cash instruments are long-only; derivatives can be shorted subject to margin.
* **Accounting** - a portfolio is a pure function of the trade list (coupons, expiries, MTM are derived), so only trades are stored. Leaderboard ranks by net worth.
* **News shocks** - from `/admin`: instant jumps in a stock, sector, FX pair, commodity or the rate curve (RATES, in bp).

## Layout

```
app/        engine.py (prices) · pricing.py (options/bonds) · instruments.py · market.py · ledger.py
            indicators.py · fundamentals.py · trading.py (order fill)
            db.py · main.py (API) · static/ (UI + admin page)
api/index.py   Vercel entrypoint        scripts/fetch_data.py   real-data builder
tests/         pytest suite             data/prices.csv         (optional) real history
```

## Known limits (v1)

* Indicators use closes only (no intraday highs/lows); fundamentals are illustrative unless you supply `data/fundamentals.csv`.
* Market orders only - no limit/stop orders yet.
* Fills don't affect other contestants' prices (everyone trades against the same replayed market).
* Polling (every 2-6 s) rather than websockets, to suit serverless. Sized for a classroom/club contest of a few hundred users; for more, add Redis caching for quotes.
* Admin auth is a single shared token; contestant login is name + PIN (no email verification).
* Concurrent orders from the *same* user are serialised by a row lock on Postgres only.
