# Research Sprint — Launch Instructions

Step-by-step guide for launching the strategy discovery agent team.

## Prerequisites

- Database running with `insider_data` populated
- All enriched backtest JSONs in `exports/backtest/`
- Python dependencies installed (`uv pip install -r requirements.txt`)

## Launch Sequence

### Step 1: Create the Team

```
TeamCreate with name "research-sprint", description "Strategy discovery: find best $100K insider trading strategy"
```

### Step 2: Create Task List (7 phases)

```
Task 1: "Profile dataset — find top 5 predictive factors" (assign: data-analyst)
Task 2: "Generate 3-5 testable hypotheses from profiling" (assign: strategy-lead)
Task 3: "Test each factor individually via quintile analysis" (assign: data-analyst, blocked by: 2)
Task 4: "Assemble 3-5 candidate strategies" (assign: strategy-lead, blocked by: 3)
Task 5: "Simulate each strategy with $100K" (assign: backtester, blocked by: 4)
Task 6: "Stress-test top strategies" (assign: critic, blocked by: 5)
Task 7: "Write investment_plan.md" (assign: strategy-lead, blocked by: 6)
```

### Step 3: Spawn Agents

Spawn 3 teammate agents via Task tool:
- `data-analyst` (subagent_type: general-purpose, agent: data-analyst)
- `backtester` (subagent_type: general-purpose, agent: backtester)
- `critic` (subagent_type: general-purpose, agent: critic)

The strategy-lead role is played by the main orchestrating agent.

### Step 4: Execute Research Flow

The strategy-lead orchestrates message flow:

```
Phase 1: SendMessage to data-analyst → "Profile dataset, find top 5 factors"
         Wait for analyst response with factor rankings
Phase 2: Lead synthesizes → generates hypotheses
Phase 3: SendMessage to data-analyst → "Test these specific factors: ..."
         Wait for quintile analysis results
Phase 4: Lead designs Strategy objects from findings
Phase 5: SendMessage to backtester → "Simulate these strategies: [code]"
         Wait for P&L results
Phase 6: SendMessage to critic → "Stress-test this strategy: [details]"
         Wait for robustness report
Phase 7: Lead writes exports/research/investment_plan.md
```

## Expected Timeline

- Phase 1-3: Data exploration (~15 min agent time)
- Phase 4-5: Strategy design + simulation (~10 min)
- Phase 6: Stress testing (~10 min)
- Phase 7: Final report (~5 min)

## Output

Final deliverable: `exports/research/investment_plan.md`
Experiment log: `exports/research/experiments.json`
