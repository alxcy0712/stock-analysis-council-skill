# Stock Analysis Council

[中文 README](README.zh-CN.md)

Fact-first stock research skill for OpenClaw, Feishu, and local shell runs.

Stock Analysis Council builds a frozen fact packet, routes the target to an asset and sector template, sends the same packet to a fixed 12-seat investment committee, validates every seat, then renders a `formal`, `draft`, or `blocked` report.

## What It Does

- Collects public market and disclosure data through a bundled AkShare-compatible HTTP collector.
- Resolves broad Chinese or English target requests such as `贵州茅台`, `腾讯控股`, `600519.SH`, and `0700.HK`.
- Freezes verified facts before any seat runs.
- Runs the same verified fact packet through 12 fixed committee seats.
- Blocks publication when evidence, schema, seat coverage, or verification gates fail.
- Produces Feishu-compatible markdown, local markdown, or structured JSON summaries.

## Safety Model

Formal publication requires all release gates to pass:

- 12/12 committee seats complete successfully.
- Every seat output matches the required schema.
- Every cited `claim_id` exists in the frozen fact packet.
- Critical facts satisfy the configured verification level.
- Placeholder URLs, empty URLs, and missing retrieval timestamps are rejected.

Draft mode keeps useful verified facts visible while preserving formal-only sections. Draft reports can show a confidence-tagged research score, data gaps, and unresolved items. Formal rating, target price, trading advice, and position advice stay gated behind `formal`.

## Main Workflow

1. `discover -> fetch -> normalize -> reconcile -> freeze_fact_packet`
2. `classify asset -> select template family -> compile active template`
3. `fanout_12_agents -> validate_outputs -> synthesize -> publish`

Every committee seat consumes the same frozen fact packet. Seats produce judgments from verified `claim_id`s.

## Architecture

![Stock Analysis Council architecture](docs/stock-analysis-council-architecture.svg)

See [docs/stock-analysis-council-architecture.md](docs/stock-analysis-council-architecture.md) for the architecture walkthrough.

## Committee Seats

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

Seat prompts live in `assets/prompts/`. The registry lives in `config/masters.json`.

## Output Modes

| Mode | Meaning | Score Policy |
|---|---|---|
| `formal` | Template minimums, evidence verification, and all 12 seats pass | Shows formal score, rating, and final verdict |
| `draft` | Useful verified facts exist while formal gates still have gaps | Shows research score plus confidence and diagnostics |
| `blocked` | Evidence, infrastructure, schema, or seat execution blocks the run | Shows blocking reason and repair points |

## Supported Targets

The bundled structured route currently focuses on:

- A-share equities: quote data, company profile, annual report announcement links, financial summaries, annual income statements.
- HK equities: quote data, core indicators, annual financial analysis, annual income statements.
- Name-to-symbol resolution through public stock lists for common company or security names.

ETF, index, futures, and commodity templates exist in `config/templates.json`. Structured collector coverage for those routes depends on the host data provider.

## Installation

Use Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install requests beautifulsoup4 lxml
```

The core tests use only local fakes by default. Live AkShare diagnostics require network access and optional upstream packages.

## Quick Start

Run a local analysis:

```bash
python scripts/run_council.py "贵州茅台" --summary-only --pretty
python scripts/run_council.py "腾讯控股" --summary-only --pretty
python scripts/run_council.py "600519.SH" --stream-progress --summary-only
```

Return a compact text summary:

```bash
python scripts/run_council.py "600519.SH" --output summary --summary-only
```

Write local markdown output:

```bash
python scripts/run_council.py "600519.SH" --platform local --report-format markdown_doc
```

## Python API

```python
from scripts.akshare_collector import AkshareCollector
from scripts.orchestrator import CouncilOrchestrator

council = CouncilOrchestrator(
    output_format="markdown_doc",
    data_collector=AkshareCollector(),
)

report = await council.analyze("600519.SH", "贵州茅台")
print(report.pipeline_status)
print(report.report_mode)
print(report.report_url)
```

## Feishu and OpenClaw Integration

Use `ChatProgressBridge` for chat liveness updates and reserve `feishu_publisher` for the final report document.

```python
from stock_analysis_council import (
    AkshareCollector,
    ChatProgressBridge,
    CouncilOrchestrator,
)

collector = AkshareCollector()

async def send_chat_progress(markdown: str, event: dict, **_: object):
    ...

council = CouncilOrchestrator(
    output_format="feishu_doc",
    data_collector=collector,
    heartbeat_interval_seconds=10.0,
    progress_callback=ChatProgressBridge(
        sender=send_chat_progress,
        interval_seconds=10.0,
    ),
)

report = await council.analyze("600519.SH", "贵州茅台")
```

See `FEISHU_INTEGRATION.md` and `references/harness-contract.md` for the full hosted runner contract.

## Evidence Overrides

Hosts can merge supplemental evidence after the structured collector runs:

```bash
python scripts/run_council.py 腾讯控股 \
  --platform local \
  --evidence-override evidence_override.json \
  --output summary
```

Override rows still pass through the same source-tier checks, dual-source verification rules, template gate, and 12-seat gate. See `references/evidence-override-format.md`.

## Key Files

| Path | Role |
|---|---|
| `scripts/orchestrator.py` | Data model, fact packet build, template routing, 12-seat execution, validation, release gate, scoring |
| `scripts/akshare_collector.py` | Bundled AkShare-compatible direct HTTP collector for A-share and HK stage-1 facts |
| `scripts/feishu_generator.py` | Markdown renderer for formal, draft, and blocked reports |
| `scripts/progress_bridge.py` | Chat-friendly progress markdown for OpenClaw and Feishu hosts |
| `scripts/run_council.py` | Local CLI entrypoint |
| `scripts/batch_processor.py` | Batch analysis and formal-only ranking |
| `config/templates.json` | Asset-class and sector template matrix |
| `config/masters.json` | Fixed 12-seat committee registry |
| `config/weights.json` | Scoring weights and risk adjustment |
| `assets/prompts/` | Seat persona prompts and shared seat contract |
| `references/harness-contract.md` | External runner and synthesis harness contract |
| `FEISHU_INTEGRATION.md` | Feishu/OpenClaw wiring guide |
| `docs/stock-analysis-council-architecture.md` | Architecture walkthrough |
| `docs/stock-analysis-council-architecture.svg` | Architecture diagram |
| `docs/scoring-confidence.md` | Research scoring and confidence policy |
| `test.py` | Regression and contract tests |

## Development Checks

Run the full local regression suite:

```bash
python test.py
```

Run focused scoring and progress checks:

```bash
python - <<'PY'
import asyncio
from test import (
    test_draft_fallback_keeps_12_seats_active,
    test_draft_report_includes_research_score_confidence_and_data_gaps,
    test_render_progress_markdown_includes_draft_diagnostics,
)

async def main():
    await test_draft_fallback_keeps_12_seats_active()
    await test_draft_report_includes_research_score_confidence_and_data_gaps()
    await test_render_progress_markdown_includes_draft_diagnostics()

asyncio.run(main())
PY
```

Run live upstream diagnostics only when you need collector health data:

```bash
python test.py --live-akshare-diagnostics
```

## Repository Hygiene

This project generates local artifacts during normal runs:

- `logs/`
- `reports/`
- `__pycache__/`
- `.DS_Store`
- `.venv/`
- local `evidence_override*.json`
- local `.env` files

The included `.gitignore` keeps those artifacts out of a fresh GitHub upload. Keep public source, configuration, prompts, references, and docs in version control.

## Change Guardrails

- Preserve structured-collector-first routing.
- Preserve the fixed 12-seat committee.
- Preserve formal publication gating.
- Keep every cited claim traceable to the frozen fact packet.
- Treat draft research scores as confidence-tagged research outputs.
- Prefer stronger validation over more narrative.
