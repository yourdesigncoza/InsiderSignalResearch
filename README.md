# InsiderSignalResearch

Research-focused insider trading signal analysis. Connects to a shared PostgreSQL database with SEC Form 3/4/5 insider trading data, detects cluster buy events, and provides backtesting infrastructure.

## Setup

```bash
uv venv
uv pip install -r requirements.txt
cp .env.example .env  # Configure DATABASE_URL
```

## Usage

```bash
# Daily screener
python scripts/dashboard.py --days-back 30 --print

# Cluster scanner
python scripts/scan_clusters.py --limit 50 --print

# Backtesting
python scripts/backtest_cluster_strategy.py
```
