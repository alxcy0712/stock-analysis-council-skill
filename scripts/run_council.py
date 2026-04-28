#!/usr/bin/env python3
"""
Local execution entrypoint for Stock Analysis Council.

This script gives hosted agents one deterministic first action:
run the local orchestrator with the bundled structured collector before
expanding into generic search.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.orchestrator import CouncilOrchestrator


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Stock Analysis Council with the bundled structured collector first.",
    )
    parser.add_argument("target", help="Security code or company/security name, for example 600519.SH or 腾讯控股")
    parser.add_argument("--stock-name", default="", help="Optional display name override")
    parser.add_argument(
        "--report-format",
        choices=("text", "feishu_doc", "markdown_doc"),
        default=None,
        help="Orchestrator render mode. Explicit value overrides platform defaults.",
    )
    parser.add_argument(
        "--platform",
        default="feishu",
        help="Host platform name. feishu defaults to Feishu publishing; other platforms default to local markdown.",
    )
    parser.add_argument(
        "--output",
        choices=("json", "summary"),
        default="json",
        help="Console output format.",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    parser.add_argument("--summary-only", action="store_true", help="Return a reduced result envelope.")
    parser.add_argument("--stream-progress", action="store_true", help="Emit progress events to stderr as JSON lines.")
    parser.add_argument("--report-dir", default="reports", help="Directory for markdown report outputs.")
    parser.add_argument(
        "--evidence-override",
        default="",
        help="Optional JSON evidence override file merged after the structured collector.",
    )
    parser.add_argument("--max-time", type=float, default=600.0, help="Whole-run timeout in seconds.")
    parser.add_argument("--collector-timeout", type=float, default=45.0, help="Collector timeout in seconds.")
    parser.add_argument("--agent-timeout", type=float, default=90.0, help="Single-seat timeout in seconds.")
    parser.add_argument("--synthesis-timeout", type=float, default=20.0, help="Harness synthesis timeout in seconds.")
    parser.add_argument("--heartbeat-interval", type=float, default=10.0, help="Heartbeat interval in seconds.")
    return parser


def _resolve_report_format(args: argparse.Namespace) -> str:
    if args.report_format:
        return args.report_format
    platform_name = str(getattr(args, "platform", "") or "").strip().lower()
    if platform_name in {"feishu", "lark"}:
        return "feishu_doc"
    return "markdown_doc"


def _build_progress_callback() -> Any:
    def emit(event: Dict[str, Any], **_: Any) -> None:
        sys.stderr.write(json.dumps(event, ensure_ascii=False) + "\n")
        sys.stderr.flush()

    return emit


def _build_summary_payload(report: Dict[str, Any], using_default_data_collector: bool) -> Dict[str, Any]:
    return {
        "symbol": report.get("symbol", ""),
        "stock_name": report.get("stock_name", ""),
        "pipeline_status": report.get("pipeline_status", ""),
        "report_mode": report.get("report_mode", ""),
        "publishable": report.get("publishable", False),
        "release_gate_passed": report.get("release_gate_passed", False),
        "rating": report.get("rating", ""),
        "overall_score": report.get("overall_score"),
        "fact_packet_id": report.get("fact_packet_id", ""),
        "active_template_id": report.get("active_template_id", ""),
        "verified_facts_count": len(report.get("verified_facts", [])),
        "collector_diagnostics_summary": report.get("collector_diagnostics_summary", {}),
        "missing_masters": report.get("missing_masters", []),
        "unresolved_items": report.get("unresolved_items", [])[:8],
        "blocked_diagnostics": report.get("blocked_diagnostics", {}),
        "report_url": report.get("report_url", ""),
        "using_default_data_collector": using_default_data_collector,
    }


def _render_summary(payload: Dict[str, Any]) -> str:
    lines = [
        f"target: {payload.get('stock_name', '')} ({payload.get('symbol', '')})",
        f"pipeline_status: {payload.get('pipeline_status', '')}",
        f"report_mode: {payload.get('report_mode', '')}",
        f"publishable: {payload.get('publishable', False)}",
        f"release_gate_passed: {payload.get('release_gate_passed', False)}",
        f"rating: {payload.get('rating', '')}",
        f"overall_score: {payload.get('overall_score')}",
        f"active_template_id: {payload.get('active_template_id', '')}",
        f"verified_facts_count: {payload.get('verified_facts_count', 0)}",
        f"using_default_data_collector: {payload.get('using_default_data_collector', False)}",
    ]
    collector_diagnostics_summary = payload.get("collector_diagnostics_summary", {}) or {}
    if collector_diagnostics_summary:
        lines.append(
            "collector_diagnostics: "
            f"errors={collector_diagnostics_summary.get('error_count', 0)}, "
            f"warnings={collector_diagnostics_summary.get('warning_count', 0)}, "
            f"fallbacks={collector_diagnostics_summary.get('fallback_count', 0)}"
        )
        top_errors = collector_diagnostics_summary.get("top_errors", [])
        if top_errors:
            lines.append("collector_top_errors:")
            lines.extend(
                f"  - {item.get('stage', '')}: {item.get('error_type', '')} {item.get('error_message', '')}".rstrip()
                for item in top_errors[:5]
            )
    unresolved_items = payload.get("unresolved_items", [])
    if unresolved_items:
        lines.append("unresolved_items:")
        lines.extend(f"  - {item}" for item in unresolved_items)
    blocked_diagnostics = payload.get("blocked_diagnostics", {}) or {}
    if blocked_diagnostics:
        lines.append(f"blocked_category: {blocked_diagnostics.get('category', '')}")
        lines.append(f"blocked_stage: {blocked_diagnostics.get('stage', '')}")
        lines.append(f"council_status: {blocked_diagnostics.get('council_status', '')}")
        lines.append(f"blocked_summary: {blocked_diagnostics.get('summary', '')}")
        claim_failures = blocked_diagnostics.get("claim_failures", [])
        if claim_failures:
            lines.append("claim_failures:")
            lines.extend(
                f"  - {item.get('claim_id', '')}: {item.get('issue', '')}"
                for item in claim_failures[:5]
            )
        next_steps = blocked_diagnostics.get("next_steps", [])
        if next_steps:
            lines.append("next_steps:")
            lines.extend(f"  - {item}" for item in next_steps[:5])
    report_url = payload.get("report_url", "")
    if report_url:
        lines.append(f"report_url: {report_url}")
    return "\n".join(lines)


async def _run(args: argparse.Namespace) -> int:
    progress_callback = _build_progress_callback() if args.stream_progress else None
    council = CouncilOrchestrator(
        output_format=_resolve_report_format(args),
        report_dir=args.report_dir,
        max_time_seconds=args.max_time,
        collector_timeout_seconds=args.collector_timeout,
        agent_timeout_seconds=args.agent_timeout,
        synthesis_timeout_seconds=args.synthesis_timeout,
        heartbeat_interval_seconds=args.heartbeat_interval,
        progress_callback=progress_callback,
        evidence_override_path=args.evidence_override or None,
    )
    with contextlib.redirect_stdout(io.StringIO()):
        report = await council.analyze(symbol=args.target, stock_name=args.stock_name or None)
    payload = council.report_to_dict(report)
    payload["using_default_data_collector"] = council.using_default_data_collector
    if args.summary_only:
        payload = _build_summary_payload(payload, council.using_default_data_collector)
    if args.output == "summary":
        sys.stdout.write(_render_summary(payload) + "\n")
        return 0

    indent = 2 if args.pretty else None
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")
    return 0


def main() -> int:
    parser = _build_arg_parser()
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
