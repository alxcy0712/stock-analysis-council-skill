# Scoring and Confidence Policy

## Goal

Every usable analysis should expose a score. The score must carry a confidence value so users can separate a formal conclusion from a research-stage estimate.

## Score Types

| Report Mode | Score Label | Meaning |
|---|---|---|
| `formal` | 正式评分 | Weighted 12-seat score after release gate passes |
| `draft` | 研究评分 | Weighted 12-seat score based on currently verified facts |
| `blocked` | 评分 | Diagnostics-only state while a blocking failure exists |

`draft` keeps the score visible and keeps formal-only outputs gated. Formal-only outputs include final rating, target price, trading advice, and position advice.

## Confidence Values

| Value | Chinese Label | Typical Condition |
|---|---|---|
| `high` | 高 | Formal gate passes and required facts meet verification requirements |
| `medium` | 中 | Main facts are verified, while quality data or non-critical facts need follow-up |
| `low` | 低 | Required claim groups, primary-source checks, conflicts, or seat coverage need repair |

The report-level confidence is stored as `score_confidence`. Seat-level confidence stays on each `master_opinion.confidence`.

## Draft Behavior

Draft mode now includes:

- `score_available=True`
- `overall_score=<0-100 research score>`
- `score_label="研究评分"`
- `score_confidence="high" | "medium" | "low"`
- `score_explanation=<short rationale>`
- `draft_diagnostics.score_disclosure="research_score"`

The Feishu markdown status card shows the research score and confidence. The 12-seat score table shows:

| 大师名称 | 评分 | 信心值 | 概述 |
|---|---:|---|---|
| 巴菲特 | 78/100 | 低 | 评分依据 and confidence rationale |

The detailed 12-seat section remains the expanded narrative area for claim IDs, thesis, counter-case, missing-data impact, watch items, and evidence bundles.

## Formal Behavior

Formal mode continues to calculate the weighted 12-seat score through `CouncilOrchestrator._calculate_rating()`. The score appears as `正式评分`, with rating and final verdict visible.

## Blocked Behavior

Blocked mode remains diagnostics-first. It exposes the blocking reason, missing masters, invalid evidence, and next repair points. Scoring resumes after the blocking condition is resolved.
