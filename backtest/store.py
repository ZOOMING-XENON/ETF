"""Persist complete research runs as independent, reproducible Parquet snapshots."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd

from .models import BacktestResult


class ResultRepository:
    def __init__(self, root: str | Path = "data/results"):
        self.root = Path(root)

    def save(self, result: BacktestResult) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
        path = self.root / run_id
        pending = self.root / ("." + run_id)
        pending.mkdir()
        # Commit the directory only after all artifacts have been written.
        try:
            for key in ("equity", "trades", "holdings", "scores", "targets", "report"):
                frame = getattr(result, key)
                frame.to_parquet(pending / f"{key}.parquet")
            result.ic.to_frame().to_parquet(pending / "ic.parquet")
            pd.DataFrame([result.metrics]).to_parquet(pending / "metrics.parquet", index=False)
            (pending / "config.json").write_text(
                json.dumps(asdict(result.config) if result.config else {}, ensure_ascii=False, indent=2), encoding="utf-8")
            (pending / "warnings.json").write_text(json.dumps(result.warnings, ensure_ascii=False, indent=2), encoding="utf-8")
            pending.rename(path)
        except Exception:
            for file in pending.iterdir():
                if file.is_file():
                    file.unlink()
            pending.rmdir()
            raise
        return path
