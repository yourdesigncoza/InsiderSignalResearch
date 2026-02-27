"""
Simple JSON experiment tracker for research sprints.

Appends experiment results to exports/research/experiments.json.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


EXPERIMENT_DIR = Path(__file__).resolve().parents[2] / "exports" / "research"
EXPERIMENT_FILE = EXPERIMENT_DIR / "experiments.json"


def log_experiment(
    experiment_id: str,
    agent: str,
    hypothesis: str,
    strategy_name: str,
    result: dict,
    notes: str = "",
) -> dict:
    """
    Log an experiment result.

    Args:
        experiment_id: Unique ID (e.g. "exp_001")
        agent: Which agent ran this (e.g. "backtester", "data-analyst")
        hypothesis: What was being tested
        strategy_name: Name of the strategy tested
        result: Dict of metrics (total_return_pct, win_rate, cagr, etc.)
        notes: Free-form notes

    Returns:
        The experiment record that was saved.
    """
    EXPERIMENT_DIR.mkdir(parents=True, exist_ok=True)

    record = {
        "id": experiment_id,
        "agent": agent,
        "hypothesis": hypothesis,
        "strategy_name": strategy_name,
        "result": result,
        "notes": notes,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    experiments = load_experiments()
    experiments.append(record)
    EXPERIMENT_FILE.write_text(json.dumps(experiments, indent=2))

    return record


def load_experiments() -> list[dict]:
    """Load all experiments from the tracker file."""
    if not EXPERIMENT_FILE.exists():
        return []
    try:
        return json.loads(EXPERIMENT_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def get_best_experiments(
    n: int = 5,
    metric: str = "total_return_pct",
) -> list[dict]:
    """Return top N experiments sorted by a given metric (descending)."""
    experiments = load_experiments()
    scored = [e for e in experiments if metric in e.get("result", {})]
    scored.sort(key=lambda e: e["result"][metric], reverse=True)
    return scored[:n]


def get_experiment_by_id(experiment_id: str) -> Optional[dict]:
    """Fetch a single experiment by its ID."""
    for e in load_experiments():
        if e["id"] == experiment_id:
            return e
    return None
