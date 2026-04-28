# Stock Analysis Council - Feishu Integration

## Current Behavior

The repository now uses a fact-first reporting pipeline:

1. Build and freeze a `FactPacket`
2. Run all 12 committee seats on the same frozen facts
3. Validate schema and claim references
4. Publish only if the full release gate passes

If the formal gate has recoverable gaps, the system generates a **draft** markdown report with a research score and confidence value.

## Output Semantics

- `report.report_url` is always safe to read as the final output location.
- With a real Feishu publisher callback, `report.report_url` is the remote Feishu URL returned by the publisher.
- Without a publisher callback, or when remote publishing fails, `report.report_url` is a **local markdown path** under `reports/`.
- File naming:
  - formal report: `reports/{symbol}_formal_report.md`
  - draft report: `reports/{symbol}_draft_report.md`

## Required Integration Shape

```python
from stock_analysis_council import (
    AkshareCollector,
    ChatProgressBridge,
    CouncilOrchestrator,
)

collector = AkshareCollector()

async def send_chat_progress(markdown: str, event: dict, **_: object):
    # Replace this with your Feishu/OpenClaw chat send-or-update call.
    # The sender should post progress into the conversation thread, not into the final doc.
    ...

council = CouncilOrchestrator(
    output_format="feishu_doc",
    heartbeat_interval_seconds=10.0,
    data_collector=collector,
    progress_callback=ChatProgressBridge(
        sender=send_chat_progress,
        interval_seconds=10.0,
    ),
)

report = await council.analyze("600519.SH", "贵州茅台")
print(report.publishable)  # formal publish gate result
print(report.report_url)   # remote URL when publisher succeeds; local fallback path otherwise
```

- `CouncilOrchestrator()` now attempts to bootstrap the bundled `AkshareCollector` automatically when `data_collector` is omitted and runtime dependencies are available.
- Hosts that control wiring should still pass `data_collector=AkshareCollector()` explicitly so stage-1 behavior stays deterministic.

## Live Progress Delivery

- `feishu_publisher` is only for the final report document. It is not a liveness channel.
- Long-run progress should be sent through `progress_callback`.
- Recommended pattern:
  - `CouncilOrchestrator(heartbeat_interval_seconds=10.0, progress_callback=ChatProgressBridge(...))`
  - let the sender update one chat reply/card in place when the host supports message updates
  - otherwise send a lightweight progress reply roughly every 10 seconds
- If the host does not wire `progress_callback`, it must at least preserve flushed stdout or tail `logs/stock_analysis_council.log`.

## Structured Fetch Strategy

- Default recommendation: use `AkshareCollector()` as the stage-1 direct HTTP collector before generic web search.
- If the host forgot to inject a collector, `CouncilOrchestrator` should still try the bundled AkShare path before degrading to replay-only or blocked-safe mode.
- In OpenClaw, do not chain to a separate `akshare` skill for stage 1. The bundled collector should call the public endpoints directly.
- Supported now:
  - A股/沪深京个股: 行情、个股信息、年报公告、财务摘要、年度利润表
  - 港股个股: 行情、核心指标、年度财务分析、年度利润表
- Expected behavior:
- if critical facts lack primary-source proof, the run should continue as `draft` and expose `研究评分 + 信心值`
  - if AkShare only returns partial evidence, keep the verified facts and continue through all 12 seats
  - do not stop at the collection stage just because browser search or one upstream endpoint is unavailable

## Current Limitation

- AkShare-compatible direct endpoints can materially improve first-step fetch coverage, but they are not a substitute for the full formal gate.
- A-share annual report公告链接可直接获取；港股年报原始公告链接通常仍需补官方 IR 或港交所来源。
- When only structured secondary sources are available, the correct output is usually `draft`, not fake `formal`.

## Formal Publication Gate

Formal output requires all of the following:

- 12/12 committee seats complete successfully
- every seat returns schema-valid output
- every cited `claim_id` exists in the frozen fact packet
- critical facts satisfy their required check level
- no conflicted or invalid evidence blocks publication

If a recoverable item needs follow-up, the report remains draft-only and displays a research score. If a blocking item appears, the report becomes blocked.

## Markdown Structure

Generated markdown is evidence-density driven:

1. Executive summary
2. Verified facts table
3. 12-seat score table
4. 12-seat committee details
5. Grounded debates
6. Release gate status
7. Data source appendix
8. Unresolved items

## Failure Handling

When `feishu_publisher` succeeds:

1. Generate markdown in memory
2. Send the markdown to the publisher callback
3. Return the remote `doc_url`

When remote publishing is unavailable or fails:

1. Save markdown locally
2. Return the local file path
3. Keep the local file as the fallback report artifact
