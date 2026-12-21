"""Settings loaded from a JSON file, with defaults for anything left out."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class PaperSettings:
    starting_cash: float = 10_000.0
    seed_with_holdings: bool = True       # start the paper account holding your real positions
    buy_fraction_of_equity: float = 0.05  # each BUY/ADD spends this share of paper equity
    trim_fraction: float = 0.25           # each TRIM sells this share of the position
    max_position_pct: float = 0.25        # no buy pushes a position above this weight
    commission: float = 0.0


@dataclass
class Settings:
    holdings_file: Path = Path("config/holdings.csv")
    data_dir: Path = Path("data")
    idle_threshold_pct: float = 20.0      # Windows counts as idle when average CPU is below this
    idle_window_seconds: int = 300        # ...averaged over this many seconds
    sample_interval_seconds: int = 5
    busy_abort_pct: float = 50.0          # a cycle stops early if recent CPU goes above this
    cycle_interval_seconds: int = 900     # minimum gap between analysis cycles
    history_period: str = "2y"
    pause_file: Path = Path("data/PAUSE") # create this file to pause analysis
    web_host: str = "0.0.0.0"
    web_port: int = 8765
    paper: PaperSettings = field(default_factory=PaperSettings)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "alto_portfolio.sqlite3"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "prices"

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items()}


_PATH_FIELDS = {"holdings_file", "data_dir", "pause_file"}


def load_settings(path: str | Path | None) -> Settings:
    s = Settings()
    if path is None or not Path(path).exists():
        return s
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    paper = raw.pop("paper", None)
    for key, value in raw.items():
        if not hasattr(s, key):
            raise ValueError(f"Unknown setting: {key}")
        setattr(s, key, Path(value) if key in _PATH_FIELDS else value)
    if paper:
        for key, value in paper.items():
            if not hasattr(s.paper, key):
                raise ValueError(f"Unknown paper setting: {key}")
            setattr(s.paper, key, value)
    return s
