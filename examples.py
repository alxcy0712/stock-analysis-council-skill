#!/usr/bin/env python3
"""
Usage examples for the fact-first Stock Analysis Council.

These examples intentionally show the required integration shape:
- use a structured collector or replay evidence
- the bundled AkShare-compatible direct HTTP collector improves draft-safe fetch coverage for A-share and HK equities
"""

from __future__ import annotations

import asyncio

from scripts.akshare_collector import AkshareCollector
from scripts.batch_processor import BatchProcessor
from scripts.orchestrator import CouncilOrchestrator


demo_collector = AkshareCollector()


async def example_single_stock():
    print("=" * 60)
    print("示例1：单只股票分析（默认使用 AkShare 兼容直连 collector）")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="feishu_doc",
        data_collector=demo_collector,
    )
    report = await council.analyze(symbol="600519.SH", stock_name="贵州茅台")

    print(f"\n股票：{report.stock_name} ({report.symbol})")
    print(f"流程状态：{report.pipeline_status}")
    print(f"正式可发布：{report.publishable}")
    print(f"评级：{report.rating_emoji} {report.rating}")
    if report.unresolved_items:
        print("未解决问题：")
        for item in report.unresolved_items[:5]:
            print(f"  - {item}")
    if report.report_url:
        print(f"\n报告路径：{report.report_url}")

    return report


async def example_batch_analysis():
    print("\n" + "=" * 60)
    print("示例2：股票池批量分析（默认使用 AkShare 兼容直连 collector，仅纳入 publishable 报告）")
    print("=" * 60)

    processor = BatchProcessor(
        output_format="feishu_doc",
        orchestrator_kwargs={"data_collector": demo_collector},
    )
    result = await processor.analyze_pool(["600519.SH", "000858.SZ"])

    print(f"\n分析股票数：{result.stocks_analyzed}")
    print(f"正式报告数：{len(result.reports)}")
    if result.summary_doc_url:
        print(f"对比文档：{result.summary_doc_url}")
    return result


async def main():
    print("\n" + "🎯" * 30)
    print("Stock Analysis Council - 使用示例")
    print("🎯" * 30 + "\n")
    await example_single_stock()


if __name__ == "__main__":
    asyncio.run(main())
