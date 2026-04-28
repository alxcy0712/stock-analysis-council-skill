#!/usr/bin/env python3
"""
Chat-friendly progress bridge helpers for hosted OpenClaw / Feishu runs.

The orchestrator already emits structured progress events. This module turns
those events into throttled markdown updates that a host can pass directly as
`progress_callback`.
"""

from __future__ import annotations

import inspect
import time
from typing import Any, Awaitable, Callable, Dict, Optional


ProgressSender = Callable[..., Awaitable[Any] | Any]


DEFAULT_FORWARD_STAGES = frozenset(
    {
        "analysis_started",
        "collect_started",
        "collect_completed",
        "collect_degraded",
        "collect_failed",
        "template_compiled",
        "council_started",
        "council_heartbeat",
        "seat_failed",
        "council_completed",
        "council_skipped",
        "debates_started",
        "report_started",
        "publish_started",
        "publish_fallback",
        "analysis_completed",
        "analysis_timed_out",
    }
)


STAGE_LABELS = {
    "analysis_started": "任务启动",
    "collect_started": "阶段 1 / 数据收集",
    "collect_completed": "阶段 1 / 数据冻结完成",
    "collect_degraded": "阶段 1 / 降级继续",
    "collect_failed": "阶段 1 / 收集失败",
    "template_compiled": "模板路由完成",
    "council_started": "阶段 2 / 12 席评议启动",
    "council_heartbeat": "阶段 2 / 评议进行中",
    "seat_failed": "席位失败",
    "council_completed": "阶段 2 / 评议完成",
    "council_skipped": "阶段 2 / 跳过",
    "debates_started": "分歧整理",
    "report_started": "阶段 3 / 报告合成",
    "publish_started": "阶段 4 / 输出发布",
    "publish_fallback": "阶段 4 / 远端发布降级",
    "analysis_completed": "分析完成",
    "analysis_timed_out": "分析超时",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _format_counts(event: Dict[str, Any]) -> str:
    total = event.get("total_seats")
    completed = event.get("completed_seats")
    running = event.get("running_seats")
    failed = event.get("failed_seats")
    pending = event.get("pending_seats")
    if total is None and completed is None and running is None and failed is None and pending is None:
        return ""

    parts = []
    if completed is not None and total is not None:
        parts.append(f"{completed}/{total} 已完成")
    elif completed is not None:
        parts.append(f"{completed} 已完成")
    if running is not None:
        parts.append(f"{running} 运行中")
    if failed is not None:
        parts.append(f"{failed} 失败")
    if pending is not None:
        parts.append(f"{pending} 待开始")
    return "，".join(parts)


def _confidence_label(value: Any) -> str:
    return {
        "high": "高",
        "medium": "中",
        "low": "低",
        "高": "高",
        "中": "中",
        "低": "低",
    }.get(str(value), str(value))


def render_progress_markdown(event: Dict[str, Any]) -> str:
    stage = _text(event.get("stage"))
    message = _text(event.get("message"))
    symbol = _text(event.get("symbol"))
    stock_name = _text(event.get("stock_name"))
    stage_label = STAGE_LABELS.get(stage, stage or "进度更新")
    target = symbol
    if stock_name and symbol and stock_name != symbol:
        target = f"{stock_name} ({symbol})"
    elif stock_name:
        target = stock_name

    lines = ["**分析进度**"]
    if target:
        lines.append(f"- 标的：{target}")
    lines.append(f"- 阶段：{stage_label}")

    counts = _format_counts(event)
    if counts:
        lines.append(f"- 进度：{counts}")

    report_mode = _text(event.get("report_mode"))
    if stage == "analysis_completed" and report_mode:
        lines.append(f"- 结果：{report_mode}")

    draft_diagnostics = event.get("draft_diagnostics")
    if stage == "analysis_completed" and isinstance(draft_diagnostics, dict) and draft_diagnostics:
        if draft_diagnostics.get("score_disclosure") == "research_score":
            score_label = _text(draft_diagnostics.get("score_label") or event.get("score_label") or "研究评分")
            score = draft_diagnostics.get("overall_score", event.get("overall_score"))
            confidence = _confidence_label(draft_diagnostics.get("score_confidence") or event.get("score_confidence") or "")
            if score is not None:
                lines.append(f"- 评分：{score_label} {score}/100（信心：{confidence}）")
        elif draft_diagnostics.get("score_suppressed"):
            lines.append("- 评分：已隐藏")
        reasons = draft_diagnostics.get("reasons") or []
        if reasons:
            lines.append(f"- Draft 原因：{_text(reasons[0])}")
        missing = draft_diagnostics.get("missing_critical_data") or []
        if missing:
            first_missing = missing[0]
            missing_label = _text(first_missing.get("label") or first_missing.get("claim_group_id"))
            missing_issue = _text(first_missing.get("issue"))
            required = _text(first_missing.get("required_check_status"))
            if first_missing.get("requires_primary_source"):
                required = f"{required} + primary source"
            requirement_text = f"；要求：{required}" if required else ""
            if missing_issue:
                lines.append(f"- 数据缺口：{missing_label} - {missing_issue}{requirement_text}")
            else:
                lines.append(f"- 数据缺口：{missing_label}{requirement_text}")

    blocked_diagnostics = event.get("blocked_diagnostics")
    if stage == "analysis_completed" and isinstance(blocked_diagnostics, dict) and blocked_diagnostics:
        category_label = _text(blocked_diagnostics.get("category_label"))
        if category_label:
            lines.append(f"- 阻断类型：{category_label}")
        council_status_label = _text(blocked_diagnostics.get("council_status_label"))
        if council_status_label:
            lines.append(f"- 委员会：{council_status_label}")
        verified_facts_count = blocked_diagnostics.get("verified_facts_count")
        if verified_facts_count is not None:
            lines.append(f"- 已验证事实：{verified_facts_count}")
        claim_failures = blocked_diagnostics.get("claim_failures") or []
        if claim_failures:
            first_failure = claim_failures[0]
            lines.append(
                f"- 首要阻断：{_text(first_failure.get('claim_id'))} - {_text(first_failure.get('issue'))}"
            )

    report_url = _text(event.get("report_url"))
    if stage == "analysis_completed" and report_url:
        lines.append(f"- 输出：{report_url}")

    error = _text(event.get("error"))
    if error:
        lines.append(f"- 异常：{error}")

    if message:
        lines.append(f"- 说明：{message}")

    timestamp = _text(event.get("timestamp"))
    if timestamp:
        lines.append(f"- 时间：{timestamp}")

    return "\n".join(lines)


class ChatProgressBridge:
    """
    Throttle orchestrator progress events into chat-safe updates.

    Hosts can pass an instance directly into `CouncilOrchestrator(progress_callback=...)`.
    The supplied sender is responsible for posting or updating the actual Feishu/OpenClaw
    chat message.
    """

    def __init__(
        self,
        sender: ProgressSender,
        interval_seconds: float = 10.0,
        forward_stages: Optional[set[str] | frozenset[str]] = None,
        now_func: Optional[Callable[[], float]] = None,
    ):
        self.sender = sender
        self.interval_seconds = max(0.0, float(interval_seconds))
        self.forward_stages = set(forward_stages or DEFAULT_FORWARD_STAGES)
        self.now_func = now_func or time.monotonic
        self._last_heartbeat_sent_at: Optional[float] = None
        self._last_payload: str = ""

    async def __call__(self, event: Dict[str, Any], **_: Any) -> None:
        stage = _text(event.get("stage"))
        if not stage or stage not in self.forward_stages:
            return

        now = self.now_func()
        if (
            stage == "council_heartbeat"
            and self.interval_seconds > 0
            and self._last_heartbeat_sent_at is not None
            and (now - self._last_heartbeat_sent_at) < self.interval_seconds
        ):
            return

        markdown = render_progress_markdown(event)
        if markdown == self._last_payload and stage == "council_heartbeat":
            return

        await self._send(markdown=markdown, event=event)
        self._last_payload = markdown
        if stage == "council_heartbeat":
            self._last_heartbeat_sent_at = now

    async def _send(self, **kwargs: Any) -> Any:
        result = self.sender(**kwargs)
        if inspect.isawaitable(result):
            return await result
        return result
