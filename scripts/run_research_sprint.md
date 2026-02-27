# Research Sprint — Launch Instructions

Step-by-step guide for launching the strategy discovery agent team.

## Prerequisites

- Database running with `insider_data` populated
- All enriched backtest JSONs in `exports/backtest/`
- Python dependencies installed (`uv pip install -r requirements.txt`)

## Data Discipline

**Data leakage prevention:** Factor discovery (Phases 1-4) uses In-Sample data only (2021-2023). OOS (2024-2025) is reserved for validation.

**Sector filtering:** All strategies must include `blocked_sectors=list(get_blocked_sic_codes())`.

## Launch Sequence

### Step 1: Create the Team

```
TeamCreate with name "research-sprint", description "Strategy discovery: find best $100K insider trading strategy (IS/OOS disciplined)"
```

### Step 2: Create Task List (7 phases)

```
Task 1: "Profile IS dataset — find top 5 predictive factors (IS only: 2021-2023)" (assign: data-analyst)
Task 2: "Generate 3-5 testable hypotheses from IS profiling" (assign: strategy-lead)
Task 3: "Test each factor via quintile analysis on IS data" (assign: data-analyst, blocked by: 2)
Task 4: "Assemble 3-5 candidate strategies with blocked_sectors" (assign: strategy-lead, blocked by: 3)
Task 5: "Optimize exit rules (stop/TP/trailing) for best strategy on IS" (assign: exit-optimizer, blocked by: 4)
Task 6: "Simulate with optimized exits — IS and OOS separately" (assign: backtester, blocked by: 5)
Task 7: "Stress-test top strategies (OOS is truly unseen)" (assign: critic, blocked by: 6)
Task 8: "Write investment_plan.md" (assign: strategy-lead, blocked by: 7)
```

### Step 3: Spawn Agents

Spawn 4 teammate agents via Task tool:
- `data-analyst` (subagent_type: general-purpose, agent: data-analyst)
- `backtester` (subagent_type: general-purpose, agent: backtester)
- `exit-optimizer` (subagent_type: general-purpose, agent: exit-optimizer)
- `critic` (subagent_type: general-purpose, agent: critic)

The strategy-lead role is played by the main orchestrating agent.

### Step 4: Execute Research Flow

The strategy-lead orchestrates message flow:

```
Phase 1: SendMessage to data-analyst →
  "Profile the IS dataset. Use:
   from src.research.data_explorer import load_in_sample_signals, compute_factor_stats
   df = load_in_sample_signals(enrich_from_db=True)
   Find top 5 predictive factors for return_90d."
  Wait for analyst response with factor rankings

Phase 2: Lead synthesizes → generates hypotheses from IS findings

Phase 3: SendMessage to data-analyst →
  "Test these specific factors on IS data:
   from src.research.data_explorer import load_in_sample_signals, compute_factor_stats
   df = load_in_sample_signals(enrich_from_db=True)
   [specific quintile analysis instructions]"
  Wait for quintile analysis results

Phase 4: Lead designs Strategy objects (all with blocked_sectors=list(get_blocked_sic_codes()))

Phase 4.5: SendMessage to exit-optimizer →
  "Optimize exit rules for this strategy on IS data:
   from src.research.data_explorer import load_enriched_signals, split_is_oos
   from src.research.daily_simulator import run_daily_simulation
   full_df = load_enriched_signals(enrich_from_db=True)
   is_df, oos_df = split_is_oos(full_df)
   Grid-search stop/TP/trailing combos. Report top 10 IS, validate top 3 OOS.
   [Strategy code]"
  Wait for exit optimization results

Phase 5: SendMessage to backtester →
  "Simulate these strategies on IS and OOS separately:
   from src.research.data_explorer import load_enriched_signals, split_is_oos
   full_df = load_enriched_signals(enrich_from_db=True)
   is_df, oos_df = split_is_oos(full_df)
   Report IS and OOS results side-by-side.
   [Strategy code]"
  Wait for P&L results

Phase 6: SendMessage to critic →
  "Stress-test this strategy. OOS data is truly unseen (factor discovery used IS only).
   from src.research.data_explorer import load_enriched_signals, split_is_oos
   full_df = load_enriched_signals(enrich_from_db=True)
   is_df, oos_df = split_is_oos(full_df)
   Verify blocked_sectors is set. Run all robustness checks.
   [Strategy details]"
  Wait for robustness report

Phase 7: Lead writes exports/research/investment_plan.md
```

## Expected Timeline

- Phase 1-3: IS data exploration (~15 min agent time)
- Phase 4-5: Strategy design + IS/OOS simulation (~10 min)
- Phase 6: Stress testing (~10 min)
- Phase 7: Final report (~5 min)

## Output

Final deliverable: `exports/research/investment_plan.md`
Experiment log: `exports/research/experiments.json`
