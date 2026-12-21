# ai-deployment

## ALTO portfolio monitor (`alto_portfolio/`)

Runs on **ALTO-1** (Windows 11). When Windows has averaged **under 20% CPU** for five minutes, it:

1. reads your holdings from `config/holdings.csv` (or `.json`),
2. pulls daily price history from Yahoo Finance via `yfinance` (cached in `data/prices/`; a failed fetch falls back to the last cached copy),
3. computes technical indicators: 50/200-day SMA, 21-day EMA, RSI(14), MACD(12,26,9), Bollinger(20,2), ATR(14),
4. scores each holding and recommends **BUY / ADD / HOLD / TRIM / SELL / AVOID**, with reasons, a confidence figure and a 2×ATR stop level,
5. acts on those recommendations in a **paper (simulated) account** and tracks it against simply holding your positions,
6. shows all of it on a dashboard at `http://ALTO-1:8765` for any device on the LAN.

It never places real orders and has no brokerage credentials.

### Being a good neighbour on ALTO-1
- Analysis runs only when the rolling CPU average is under `idle_threshold_pct` (20%), at below-normal priority.
- A running cycle stops if recent CPU goes above `busy_abort_pct` (50%), then waits for idle again.
- Cycles are at least `cycle_interval_seconds` (15 min) apart.
- Create the file `data/PAUSE` to pause analysis; delete it to resume. The dashboard stays up.

### Install on ALTO-1
```powershell
git clone https://github.com/granar1990/ai-deployment.git
cd ai-deployment
powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1   # elevated PowerShell
notepad config\holdings.csv                                             # your real positions
```
The installer creates `.venv`, copies `config/settings.example.json` → `config/settings.json` and the example holdings (it never overwrites yours), registers a logon Scheduled Task, and opens port 8765 on the **Private** firewall profile only. `deploy\windows\run-once.cmd` runs one cycle immediately; `deploy\windows\uninstall.ps1` removes the task and firewall rule.

`config/settings.json`, `config/holdings.*` and `data/` are git-ignored so your positions are never committed.

### How the score works
| Component | Bullish | Bearish |
|---|---|---|
| Price vs 200-day SMA | above: +1 | below: −1 |
| 50-day vs 200-day SMA | above: +1 | below: −1 |
| MACD histogram | positive & rising: +1 | negative & falling: −1 |
| RSI(14) | < 30 **in an uptrend**: +1 | > 70: −1 in a downtrend, −0.5 in an uptrend |
| Bollinger(20,2) | close below lower band **in an uptrend**: +0.5 | close above upper band: −0.5 |

Score ≥ 2.5 → BUY (ADD if held). −2.5 < score ≤ −1 → TRIM if held. Score ≤ −2.5 → SELL if held. Not held and bearish → AVOID. Otherwise HOLD.
Risk rules then apply to held positions: above the position cap (25%) → TRIM, and down more than 20% from cost basis while below the 200-day → SELL. When a risk rule changes the action, the dashboard marks it with ● and the trade log gives the reason.

The paper account starts with your holdings plus `starting_cash`. It spends 5% of equity per BUY/ADD (never above the position cap), sells 25% per TRIM and all of it per SELL, at most one trade per symbol per day.

### Develop / test
```bash
pip install -e ".[dev]"
pytest
python -m alto_portfolio.service --config config/settings.json --once --ignore-idle
```
