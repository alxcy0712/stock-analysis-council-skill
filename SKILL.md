---
name: stock_analysis_council
description: |
  Runs the local stock analysis council workflow for stocks, ETFs, indexes, and futures/commodities. Use when the user asks for security research, committee-style analysis, sector-template fit, or a memo on a symbol or company name. First action: run `python scripts/run_council.py ...` or call `CouncilOrchestrator(...)` directly. Stage 1 uses the bundled AkShare-compatible structured collector first, including local name-to-symbol resolution; generic web search begins only after structured collector coverage is exhausted.
---

# Stock Analysis Council

## Immediate action

For target-analysis requests, start with the local runner.

```bash
python scripts/run_council.py "贵州茅台" --summary-only --pretty
python scripts/run_council.py "腾讯控股" --summary-only --pretty
python scripts/run_council.py "600519.SH" --stream-progress --summary-only
```

Use the Python API when the host can call code directly:

```python
from scripts.orchestrator import CouncilOrchestrator

council = CouncilOrchestrator(output_format="text")
report = await council.analyze("腾讯控股")
```

## Routing rule

- Route broad requests such as `分析某公司`, `看看某只股票`, `研究某个证券代码`, `分析某只 ETF`, `分析某个指数`, `分析某个期货品种` directly into this skill.
- Prefer the bundled local runner or orchestrator API before any browser-style multi-search flow.
- Let the bundled collector resolve company names to symbols when possible.
- Use generic web search only after the structured collector leaves important gaps.

## Workflow

Follow this order:

1. `discover -> fetch -> normalize -> reconcile -> freeze_fact_packet`
2. `classify asset -> select template family -> compile active template`
3. `fanout_12_agents -> validate_outputs -> synthesize -> publish`

The 12 seats are fixed:

- `buffett`
- `munger`
- `klarman`
- `duan`
- `fisher`
- `lynch`
- `marks`
- `bogle`
- `retail`
- `institutional`
- `technical`
- `policy`

Every seat consumes the same frozen fact packet. Seats do not fetch their own facts.

## Gate rules

- `formal`: template minimums complete, evidence valid, critical claims verified at required level, 12/12 seats valid
- `draft`: verified facts available, minimum packet incomplete or formal gate incomplete
- `blocked`: invalid evidence, no usable verified facts, seat failure, schema failure, or infrastructure failure

Draft output carries verified facts, gaps, 12 seat views, and a confidence-tagged `研究评分`. Formal-only outputs such as final rating, target price, and trading advice stay inside `formal`.

## Context assembly

Inject only:

1. `global_protocol`
2. active `asset_class_base`
3. active `sector_override`
4. seat persona prompt
5. shared seat contract

This keeps runtime prompts short and sector-specific.

## Harness rule

- Use `seat_task` when wiring an external `subagent_runner`
- Use `synthesis_task` when wiring an external `harness_synthesizer`
- Keep release gating inside the native orchestrator
- Validate external seat output through the orchestrator before report synthesis

## Files to use

- `scripts/run_council.py`: default local execution entry
- `references/harness-contract.md`: runtime and harness contract
- `FEISHU_INTEGRATION.md`: progress and publish wiring
- `config/templates.json`: active template registry
- `docs/scoring-confidence.md`: scoring and confidence policy
- `scripts/orchestrator.py`: gate logic and validation

## Change guardrails

- Preserve the structured-collector-first route
- Preserve the 12-seat publication gate
- Prefer stronger validation over more narrative
- Preserve verified `claim_id` traceability through the whole pipeline
