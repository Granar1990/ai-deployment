"""Ties it together: an idle-gated analysis loop plus the dashboard web server.

    alto-portfolio --config config/settings.json            # run forever (dashboard + loop)
    alto-portfolio --config config/settings.json --once --ignore-idle   # one cycle now, then exit
"""
from __future__ import annotations

import argparse
import logging
import threading
import time
from pathlib import Path

from .config import Settings, load_settings
from .data import PriceSource
from .holdings import load_holdings
from .idle import IdleGate, lower_own_priority
from .indicators import compute_all
from .paper import PaperAccount
from .store import Store, now
from .strategy import evaluate

log = logging.getLogger("alto_portfolio")


class Monitor:
    def __init__(self, settings: Settings, gate: IdleGate | None = None, prices: PriceSource | None = None) -> None:
        self.s = settings
        self.store = Store(settings.db_path)
        self.prices = prices or PriceSource(settings.cache_dir, settings.history_period)
        self.gate = gate or IdleGate(
            settings.idle_threshold_pct, settings.idle_window_seconds,
            settings.sample_interval_seconds, settings.busy_abort_pct,
        )
        self.paper = PaperAccount(self.store, settings.paper)
        self.last_prices: dict[str, float] = {}
        self.indicator_frames: dict = {}
        self.state = "starting"
        self.next_run_at: float = 0.0
        self._stop = threading.Event()

    # one analysis cycle
    def run_cycle(self, check_busy: bool = True) -> str:
        cycle_id = self.store.start_cycle()
        self.state = "analyzing"
        try:
            holdings = load_holdings(self.s.holdings_file)
        except Exception as exc:
            self.store.finish_cycle(cycle_id, "error", f"holdings: {exc}")
            self.state = "error"
            log.error("Could not load holdings: %s", exc)
            return "error"

        frames, sources = {}, {}
        for h in holdings:
            if check_busy and self.gate.recently_busy():
                self.store.finish_cycle(cycle_id, "aborted", "Windows became busy")
                self.state = "waiting-for-idle"
                log.info("Cycle %s stopped: Windows became busy", cycle_id)
                return "aborted"
            df, src = self.prices.history(h.symbol)
            sources[h.symbol] = src
            if df is not None and not df.empty:
                frames[h.symbol] = compute_all(df)
                self.last_prices[h.symbol] = float(df["Close"].iloc[-1])

        real_value = sum(h.shares * self.last_prices.get(h.symbol, h.cost_basis or 0) for h in holdings)
        self.paper.ensure_initialized(holdings, self.last_prices)

        trades = []
        for h in holdings:
            px = self.last_prices.get(h.symbol)
            weight = (h.shares * px / real_value) if px and real_value else None
            rec = evaluate(h.symbol, frames.get(h.symbol), held=h.shares > 0, cost_basis=h.cost_basis,
                           weight=weight, max_position_pct=self.s.paper.max_position_pct).to_dict()
            rec["data_source"] = sources.get(h.symbol)
            self.store.save_recommendation(cycle_id, rec)
            trade = self.paper.apply(rec, self.last_prices)
            if trade:
                trades.append(trade)

        baseline = real_value + (self.s.paper.starting_cash if self.s.paper.seed_with_holdings else 0)
        self.paper.snapshot(self.last_prices, baseline)
        self.indicator_frames = frames
        missing = [s for s, src in sources.items() if src == "none"]
        note = f"{len(holdings)} symbols, {len(trades)} paper trades" + (f"; no data for {', '.join(missing)}" if missing else "")
        self.store.finish_cycle(cycle_id, "ok", note)
        log.info("Cycle %s done: %s", cycle_id, note)
        return "ok"

    # loop
    def paused(self) -> bool:
        return Path(self.s.pause_file).exists()

    def loop(self) -> None:
        self.gate.start()
        while not self._stop.is_set():
            if self.paused():
                self.state = "paused"
            elif time.time() < self.next_run_at:
                self.state = "sleeping"
            elif not self.gate.is_idle():
                self.state = "waiting-for-idle"
            else:
                try:
                    result = self.run_cycle()
                except Exception:
                    log.exception("Cycle crashed")
                    result = "error"
                if result != "aborted":
                    self.next_run_at = time.time() + self.s.cycle_interval_seconds
                self.state = "sleeping" if result == "ok" else self.state
            self._stop.wait(self.s.sample_interval_seconds)

    def stop(self) -> None:
        self._stop.set()
        self.gate.stop()

    def status(self) -> dict:
        return {
            "state": self.state,
            "server_time": now(),
            "next_run_in_seconds": max(0, int(self.next_run_at - time.time())),
            "paused": self.paused(),
            "idle": self.gate.status(),
            "last_cycle": self.store.last_cycle(),
        }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="ALTO portfolio monitor")
    ap.add_argument("--config", default="config/settings.json")
    ap.add_argument("--once", action="store_true", help="run one cycle and exit")
    ap.add_argument("--ignore-idle", action="store_true", help="with --once: do not wait for Windows to be idle")
    ap.add_argument("--no-web", action="store_true", help="run the loop without the dashboard")
    args = ap.parse_args(argv)

    settings = load_settings(args.config)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(settings.data_dir / "alto_portfolio.log", encoding="utf-8")],
    )
    lower_own_priority()
    monitor = Monitor(settings)

    if args.once:
        if not args.ignore_idle:
            monitor.gate.start()
            log.info("Waiting for Windows to average under %.0f%% CPU...", settings.idle_threshold_pct)
            monitor.gate.wait_until_idle()
        print(monitor.run_cycle(check_busy=not args.ignore_idle))
        return

    worker = threading.Thread(target=monitor.loop, name="monitor", daemon=True)
    worker.start()
    if args.no_web:
        try:
            worker.join()
        except KeyboardInterrupt:
            monitor.stop()
        return

    import uvicorn
    from .web.app import create_app

    log.info("Dashboard on http://%s:%s", settings.web_host, settings.web_port)
    uvicorn.run(create_app(monitor), host=settings.web_host, port=settings.web_port, log_level="warning")
    monitor.stop()


if __name__ == "__main__":
    main()
