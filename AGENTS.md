# Stock Analysis Council - AGENTS Memory

## Project Purpose

- This repository implements a fact-first stock research skill used with OpenClaw and Feishu.
- The system simulates a fixed 12-seat investment committee.
- Formal publication is forbidden unless all 12 seats complete successfully and every cited claim is verified.

## Deployment Context

- Main deployment target: Tencent Cloud with OpenClaw.
- Available model families may include Kimi, GLM, MiniMax, and Hunyuan.
- Data boundary is public web sources plus official disclosures.
- The system must tolerate incomplete outputs and prefer `draft` over guessed certainty.

## Non-Negotiable Workflow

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

Every seat consumes the same frozen fact packet. Seats may not fetch their own facts.

## Structured Collection

- The repository now ships a bundled AkShare-compatible direct HTTP collector for A-share and HK equity stage-1 fetch.
- Default route: bundled structured collector first, generic web search only after structured endpoints are exhausted.
- The bundled structured route now includes local company-name to symbol resolution backed by public stock lists, so broad target requests can stay inside the skill entrypoint.
- In OpenClaw, broad target requests such as `分析某公司`, `看看某只股票`, `研究某个证券代码`, `分析某只 ETF`, or `分析某个指数` should route directly into this skill instead of starting with a browser-style multi-search pass.
- If the host does not inject `data_collector` explicitly, the orchestrator should still attempt to bootstrap the bundled collector when runtime dependencies are available.

## Verification Rules

- Source tiers:
  - `primary`: exchange filings, company filings, IR
  - `secondary`: Eastmoney, 10jqka, Yahoo Finance, Reuters, Bloomberg
  - `tertiary`: general news, communities, sentiment sources
- Core financial facts require `double_checked` with at least one primary source:
  - `core_financial`
- Market and valuation facts require `double_checked`:
  - `price`
  - `market_cap`
  - `valuation_input`
- Policy, institutional rating, industry event, sentiment, and technical signals default to `double_checked`.
- Placeholder URLs, empty URLs, or missing retrieval timestamps are invalid evidence and must block publication.

## Report Modes

- `formal`: template packet complete, verification gate complete, 12/12 seats valid
- `draft`: useful verified facts exist, but minimum packet or formal gate is incomplete
- `blocked`: invalid evidence, no usable facts, seat execution failure, severe schema failure, or infrastructure failure

Draft must not contain final score, final rating, target price, or trading/position advice.

## Context Assembly Rules

Runtime prompt assembly must stay minimal:

1. `global_protocol`
2. active `asset_class_base`
3. active `sector_override`
4. seat persona prompt
5. shared seat contract

Do not inject unrelated industry templates once the active route is known.

## Template Matrix

Asset class bases:

- `equity`
- `index_etf`
- `futures_commodity`

Sector overrides:

- `generic_equity`
- `bank`
- `insurance`
- `broker_exchange`
- `consumer_staples`
- `manufacturing_industrial`
- `internet_platform`
- `semiconductor`
- `new_energy`
- `healthcare_biotech`
- `real_estate`
- `telecom_utility`
- `energy_materials`
- `generic_index_etf`
- `generic_futures_commodity`

Each active template defines:

- `required_claim_groups`
- `optional_claim_groups`
- `blocked_if_missing`
- `formal_only_sections`
- `seat_weight_profile`

Missing template minimum packet data forces `draft`.

## Seat Output Contract

Every seat returns:

- `seat_json`
- `seat_narrative`

`seat_json` must contain:

- `seat_verdict`
- `persona_line`
- `verified_claim_ids`
- `evidence_backed_thesis`
- `counter_case`
- `missing_data_impact`
- `watch_items`
- `draft_mode_behavior`

Constraints:

- Only verified claim_ids may be cited
- Narrative may not introduce new numbers
- `formal` narrative length: `250-400`
- `draft` narrative length: `120-220`

## Harness Split

- OpenClaw native workflow handles collection, validation, committee supervision, and release gating.
- ACP or other synthesis harnesses may synthesize only from the frozen fact packet and validated seat outputs.
- If harness is unavailable, native fallback remains active and release gating stays unchanged.

## Key Files

- `scripts/orchestrator.py`
  Core data model, fact packet build, template routing, 12-seat supervision, release gate, and synthesis.
- `scripts/run_council.py`
  Default local execution entrypoint for hosted agents and shell-based skill runs.
- `scripts/feishu_generator.py`
  Status-card-first markdown renderer for `formal`, `draft`, and `blocked`.
- `scripts/batch_processor.py`
  Batch execution and formal-only ranking.
- `references/harness-contract.md`
  Structured runner and harness contract for external LLM execution.
- `test.py`
  Skill 2.0 regression and contract tests.

## Known Limitations

- The bundled AkShare-compatible collector improves stage-1 fetch coverage, but it does not bypass the formal publication gate.
- When runtime dependencies, network access, or primary-source verification are insufficient, runs may still remain `draft` or `blocked`.
- Native subagent fallback is deterministic and grounded, but it is not a substitute for a stronger external synthesis model.

## Change Guardrails

- Do not reintroduce placeholder evidence, fabricated URLs, or fake remote doc URLs.
- Do not relax the 12-seat publication gate without explicit user approval.
- Prefer stronger validation over more narrative.
