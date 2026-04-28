#!/usr/bin/env python3
"""
Batch Processor for Stock Pool Analysis.

Only publishable reports enter the ranking by default.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from scripts.orchestrator import AnalysisReport, CouncilOrchestrator


@dataclass
class BatchResult:
    """Results from analyzing a pool of stocks."""

    analysis_date: str
    stocks_analyzed: int
    reports: List[AnalysisReport]
    ranking: List[Dict[str, Any]]
    summary_doc_url: Optional[str] = None
    detailed_reports_urls: List[str] | None = None


class BatchProcessor:
    """Process multiple symbols with one orchestrator configuration."""

    def __init__(
        self,
        masters: str | List[str] = "all",
        min_score: int = 0,
        max_concurrent: int = 3,
        output_format: str = "feishu_doc",
        orchestrator_kwargs: Optional[Dict[str, Any]] = None,
    ):
        self.masters = masters
        self.min_score = min_score
        self.max_concurrent = max(1, max_concurrent)
        self.output_format = output_format
        self.orchestrator_kwargs = orchestrator_kwargs or {}

    async def analyze_pool(
        self,
        symbols: List[str],
        collected_data_map: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> BatchResult:
        print(f"🎯 Batch analysis started for {len(symbols)} stocks...")
        print(f"   Masters: {self.masters}")
        print(f"   Min score filter: {self.min_score}")
        print(f"   Max concurrent: {self.max_concurrent}")

        orchestrator = CouncilOrchestrator(
            masters=self.masters,
            output_format=self.output_format,
            **self.orchestrator_kwargs,
        )
        semaphore = asyncio.Semaphore(self.max_concurrent)

        async def analyze_with_limit(symbol: str) -> Optional[AnalysisReport]:
            async with semaphore:
                try:
                    report = await orchestrator.analyze(
                        symbol,
                        collected_data=(collected_data_map or {}).get(symbol),
                    )
                    if not report.publishable:
                        print(f"   ⏭️  {symbol} skipped (report incomplete)")
                        return None
                    if report.overall_score is None or report.overall_score < self.min_score:
                        print(
                            f"   ⏭️  {symbol} skipped "
                            f"(score {report.overall_score} < {self.min_score})"
                        )
                        return None
                    return report
                except Exception as exc:
                    print(f"   ❌ Error analyzing {symbol}: {exc}")
                    return None

        results = await asyncio.gather(*(analyze_with_limit(symbol) for symbol in symbols))
        reports = [result for result in results if result is not None]
        print(f"\n✅ Completed: {len(reports)}/{len(symbols)} stocks publishable")

        ranking = self._generate_ranking(reports)
        batch_result = BatchResult(
            analysis_date=datetime.now().isoformat(),
            stocks_analyzed=len(symbols),
            reports=reports,
            ranking=ranking,
        )

        if self.output_format == "feishu_doc":
            batch_result.summary_doc_url = await self._generate_comparison_doc(reports)
            batch_result.detailed_reports_urls = [report.report_url for report in reports if report.report_url]

        self._print_summary(batch_result)
        return batch_result

    def _generate_ranking(self, reports: List[AnalysisReport]) -> List[Dict[str, Any]]:
        ranking = []
        for report in sorted(reports, key=lambda item: item.overall_score or 0, reverse=True):
            ranking.append(
                {
                    "symbol": report.symbol,
                    "stock_name": report.stock_name,
                    "score": report.overall_score or 0,
                    "rating": report.rating,
                    "rating_emoji": report.rating_emoji,
                    "consensus_factors": report.consensus_factors[:2],
                    "risk_warnings": report.risk_warnings[:2],
                }
            )
        return ranking

    async def _generate_comparison_doc(self, reports: List[AnalysisReport]) -> str:
        if not reports:
            return ""

        report_dir = Path(self.orchestrator_kwargs.get("report_dir", "reports"))
        report_dir.mkdir(parents=True, exist_ok=True)
        file_path = report_dir / "comparison_summary.md"

        lines = [
            "# 批量对比汇总",
            "",
            "| 标的 | 评分 | 评级 |",
            "|------|------|------|",
        ]
        for report in reports:
            lines.append(
                f"| {report.stock_name}({report.symbol}) | {report.overall_score}/100 | "
                f"{report.rating_emoji} {report.rating} |"
            )

        file_path.write_text("\n".join(lines), encoding="utf-8")
        return str(file_path)

    def _print_summary(self, result: BatchResult) -> None:
        print("\n" + "=" * 60)
        print("📊 BATCH ANALYSIS SUMMARY")
        print("=" * 60)
        print(f"Total stocks: {result.stocks_analyzed}")
        print(f"Publishable reports: {len(result.reports)}")
        print(f"Date: {result.analysis_date}")

        print("\n🏆 TOP RANKINGS:")
        print("-" * 60)
        for index, stock in enumerate(result.ranking[:10], 1):
            print(
                f"{index:2d}. {stock['stock_name']:<12} "
                f"{stock['rating_emoji']} {stock['score']:3d}/100 "
                f"[{stock['rating']}]"
            )

        if len(result.ranking) > 10:
            print(f"\n... and {len(result.ranking) - 10} more")

        print("\n" + "=" * 60)


if __name__ == "__main__":
    async def main() -> None:
        processor = BatchProcessor(output_format="text")
        await processor.analyze_pool(["600519.SH", "000858.SZ"])

    asyncio.run(main())
