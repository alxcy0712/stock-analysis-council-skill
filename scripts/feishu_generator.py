#!/usr/bin/env python3
"""
Feishu-compatible markdown generator.

Skill 2.0 report order:
- status card
- summaries
- verified facts
- missing critical data
- 12-seat opinions
- disagreements
- final verdict (formal only)
- data sources appendix
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime
from typing import Any, Dict, List


class FeishuDocGenerator:
    """Render formal, draft, and blocked reports as Markdown."""

    RATING_EMOJIS = {
        "极力推荐": "⭐⭐⭐⭐⭐",
        "推荐": "🔶🔶🔶🔶",
        "中性": "➖➖➖",
        "不推荐": "▼▼▼",
        "极力不推荐": "❌❌❌❌❌",
        "待发布": "⏳",
        "草稿": "📝",
        "阻断": "⛔",
    }
    MODE_LABELS = {
        "formal": "正式报告",
        "draft": "研究草稿",
        "blocked": "阻断状态",
    }
    CONFIDENCE_LABELS = {
        "high": "高",
        "medium": "中",
        "low": "低",
        "高": "高",
        "中": "中",
        "低": "低",
    }
    MASTER_NAME_LABELS = {
        "buffett": "巴菲特",
        "munger": "芒格",
        "klarman": "卡拉曼",
        "duan": "段永平",
        "fisher": "费雪",
        "lynch": "林奇",
        "marks": "霍华德·马克斯",
        "bogle": "博格",
        "retail": "散户情绪",
        "institutional": "机构分析师",
        "technical": "技术派",
        "policy": "政策观察者",
    }

    def generate_report(self, report_data: Dict[str, Any] | Any) -> str:
        data = self._normalize_report_data(report_data)
        sections = [
            self._generate_header(data),
            self._generate_status_card(data),
            self._generate_summaries(data),
            self._generate_draft_diagnostics(data),
            self._generate_verified_facts(data),
            self._generate_missing_critical_data(data),
            self._generate_quality_data_gaps(data),
            self._generate_master_score_table(data),
            self._generate_master_opinions(data),
            self._generate_debates(data),
            self._generate_final_verdict(data),
            self._generate_data_sources(data),
            self._generate_execution_notes(data),
            self._generate_footer(data),
        ]
        return "\n\n".join(section for section in sections if section)

    def _normalize_report_data(self, report_data: Dict[str, Any] | Any) -> Dict[str, Any]:
        if isinstance(report_data, dict):
            return report_data
        if is_dataclass(report_data):
            return asdict(report_data)
        if hasattr(report_data, "__dict__"):
            return dict(report_data.__dict__)
        raise TypeError("report_data must be dict or dataclass-like object")

    def _escape_markdown_cell(self, value: Any) -> str:
        text = str(value)
        return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br/>")

    def _mode_label(self, data: Dict[str, Any]) -> str:
        return self.MODE_LABELS.get(data.get("report_mode", ""), "未知状态")

    def _confidence_label(self, value: Any) -> str:
        return self.CONFIDENCE_LABELS.get(str(value), str(value))

    def _master_display_name(self, opinion: Dict[str, Any]) -> str:
        master_id = str(opinion.get("master_id", ""))
        return self.MASTER_NAME_LABELS.get(master_id, str(opinion.get("master_name", master_id)))

    def _generate_header(self, data: Dict[str, Any]) -> str:
        stock_name = data.get("stock_name", "")
        symbol = data.get("symbol", "")
        return f"# {stock_name}({symbol}) - {self._mode_label(data)}"

    def _generate_status_card(self, data: Dict[str, Any]) -> str:
        report_mode = data.get("report_mode", "")
        rating = data.get("rating", "待发布")
        emoji = self.RATING_EMOJIS.get(rating, "⏳")
        score_label = data.get("score_label") or ("正式评分" if report_mode == "formal" else "评分")
        score_text = (
            f"{data.get('overall_score')}/100"
            if data.get("score_available") and data.get("overall_score") is not None
            else "N/A"
        )
        score_confidence = self._confidence_label(data.get("score_confidence", ""))
        context_ids = ", ".join(data.get("active_context_ids", [])) or "N/A"
        lines = [
            "## 状态卡片",
            "",
            "| 字段 | 值 |",
            "|------|------|",
            f"| 报告状态 | {self._escape_markdown_cell(self._mode_label(data))} |",
            f"| 发布门禁 | {'通过' if data.get('release_gate_passed') else '未通过'} |",
            f"| 流程状态 | {self._escape_markdown_cell(data.get('pipeline_status', 'unknown'))} |",
            f"| 活动模板 | {self._escape_markdown_cell(data.get('active_template_id', ''))} |",
            f"| 上下文装配 | {self._escape_markdown_cell(context_ids)} |",
            f"| 事实包ID | {self._escape_markdown_cell(data.get('fact_packet_id', ''))} |",
            f"| 分析时间 | {self._escape_markdown_cell(data.get('analysis_date', datetime.now().isoformat()))} |",
            f"| {self._escape_markdown_cell(score_label)} | {self._escape_markdown_cell(score_text)} |",
            f"| 评分信心 | {self._escape_markdown_cell(score_confidence or 'N/A')} |",
            f"| 最终评级 | {emoji} {self._escape_markdown_cell(rating if report_mode == 'formal' else 'N/A')} |",
        ]

        if report_mode == "blocked":
            blocked_diagnostics = data.get("blocked_diagnostics", {}) or {}
            lines.append("\n**Blocked Details**")
            lines.append(f"- 失败阶段：{self._escape_markdown_cell(data.get('pipeline_status', 'blocked'))}")
            if blocked_diagnostics:
                lines.append(
                    f"- 阻断类型：{self._escape_markdown_cell(blocked_diagnostics.get('category_label', ''))}"
                )
                lines.append(
                    f"- 委员会状态：{self._escape_markdown_cell(blocked_diagnostics.get('council_status_label', ''))}"
                )
                lines.append(
                    f"- 已验证事实：{self._escape_markdown_cell(blocked_diagnostics.get('verified_facts_count', 0))}"
                )
                if blocked_diagnostics.get("summary"):
                    lines.append(
                        f"- 核心诊断：{self._escape_markdown_cell(blocked_diagnostics.get('summary', ''))}"
                    )
            for item in data.get("blocked_reasons", []):
                lines.append(f"- 阻断原因：{item}")
            for item in blocked_diagnostics.get("claim_failures", [])[:5]:
                lines.append(
                    f"- Claim 阻断：`{self._escape_markdown_cell(item.get('claim_id', ''))}` "
                    f"{self._escape_markdown_cell(item.get('issue', ''))}"
                )
            for item in blocked_diagnostics.get("next_steps", [])[:5]:
                lines.append(f"- 建议动作：{self._escape_markdown_cell(item)}")
            for item in data.get("missing_masters", []):
                lines.append(f"- 失败席位：`{item}`")
            invalid_sources = (data.get("verification_summary", {}) or {}).get("invalid_evidence_reasons", [])
            for item in invalid_sources:
                lines.append(f"- 来源不合规：{item}")
            retries = [
                run for run in data.get("agent_runs", [])
                if isinstance(run, dict) and int(run.get("retry_count", 0)) > 0
            ]
            if retries:
                lines.append("- 已执行重试：")
                lines.extend(
                    f"  - `{run.get('master_id', '')}` 重试 {run.get('retry_count', 0)} 次"
                    for run in retries
                )
        elif report_mode == "draft":
            draft_diagnostics = data.get("draft_diagnostics", {}) or {}
            lines.append("\n- 当前输出 draft 研究稿，formal 专属结论字段留在 formal 输出中。")
            if draft_diagnostics.get("score_disclosure") == "research_score":
                lines.append(f"- 评分状态：{self._escape_markdown_cell(score_label)}")
            if data.get("score_explanation"):
                lines.append(f"- 信心说明：{self._escape_markdown_cell(data.get('score_explanation', ''))}")
        return "\n".join(lines)

    def _generate_summaries(self, data: Dict[str, Any]) -> str:
        lines = ["## 摘要"]
        summary = data.get("summary")
        if summary:
            lines.append(f"\n{summary}")
        verified_facts_summary = data.get("verified_facts_summary")
        if verified_facts_summary:
            lines.append("\n### Verified Facts Summary")
            lines.append(verified_facts_summary)
        inference_summary = data.get("inference_summary")
        if inference_summary:
            lines.append("\n### Inference Summary")
            lines.append(inference_summary)
        return "\n".join(lines)

    def _generate_verified_facts(self, data: Dict[str, Any]) -> str:
        facts = data.get("verified_facts", [])
        if not facts:
            return "## ✅ Verified Facts\n\n无可用已验证事实。"

        lines = [
            "## ✅ Verified Facts",
            "",
            "| Claim ID | Claim Group | 标签 | 数值 | 类型 | 实际校验 | 要求校验 |",
            "|------|------|------|------|------|------|------|",
        ]
        for fact in facts:
            value = f"{fact.get('value', '')}{fact.get('unit', '')}"
            lines.append(
                f"| `{self._escape_markdown_cell(fact.get('claim_id', ''))}` "
                f"| {self._escape_markdown_cell(fact.get('claim_group_id', ''))} "
                f"| {self._escape_markdown_cell(fact.get('label', ''))} "
                f"| {self._escape_markdown_cell(value)} "
                f"| {self._escape_markdown_cell(fact.get('fact_type', ''))} "
                f"| {self._escape_markdown_cell(fact.get('verification_status', ''))} "
                f"| {self._escape_markdown_cell(fact.get('required_status', ''))} |"
            )
        return "\n".join(lines)

    def _generate_missing_critical_data(self, data: Dict[str, Any]) -> str:
        missing = data.get("missing_critical_data", [])
        if not missing:
            return ""
        lines = ["## Missing Critical Data"]
        for item in missing:
            lines.append(
                f"- `{self._escape_markdown_cell(item.get('claim_group_id', ''))}` "
                f"{self._escape_markdown_cell(item.get('label', ''))}"
            )
        return "\n".join(lines)

    def _generate_quality_data_gaps(self, data: Dict[str, Any]) -> str:
        gaps = data.get("quality_data_gaps", [])
        if not gaps:
            return ""
        lines = ["## Quality Data Gaps"]
        for item in gaps:
            lines.append(
                f"- `{self._escape_markdown_cell(item.get('claim_group_id', ''))}` "
                f"{self._escape_markdown_cell(item.get('label', ''))}"
            )
        return "\n".join(lines)

    def _generate_draft_diagnostics(self, data: Dict[str, Any]) -> str:
        if data.get("report_mode") != "draft":
            return ""
        diagnostics = data.get("draft_diagnostics", {}) or {}
        if not diagnostics:
            return ""
        lines = ["## Draft 诊断"]
        if diagnostics.get("summary"):
            lines.append(f"\n{diagnostics.get('summary')}")
        if diagnostics.get("score_disclosure") == "research_score":
            score_label = diagnostics.get("score_label", "研究评分")
            score = diagnostics.get("overall_score", "N/A")
            confidence = self._confidence_label(diagnostics.get("score_confidence", ""))
            lines.append(f"- 评分状态：{score_label}")
            lines.append(f"- {score_label}：{score}/100")
            lines.append(f"- 评分信心：{confidence}")
        if diagnostics.get("score_explanation"):
            lines.append(f"- 信心说明：{diagnostics.get('score_explanation')}")
        reasons = diagnostics.get("reasons", [])
        if reasons:
            lines.append("- Draft 原因：")
            lines.extend(f"  - {item}" for item in reasons[:8])
        missing = diagnostics.get("missing_critical_data", [])
        if missing:
            lines.append("- 数据缺口：")
            lines.extend(
                "  - "
                f"`{self._escape_markdown_cell(item.get('claim_group_id', ''))}` "
                f"{self._escape_markdown_cell(item.get('label', ''))}："
                f"{self._escape_markdown_cell(item.get('issue', ''))}"
                f" 要求：{self._escape_markdown_cell(self._format_verification_requirement(item))}"
                for item in missing[:8]
            )
        quality_gaps = diagnostics.get("quality_data_gaps", [])
        if quality_gaps:
            lines.append("- 质量数据缺口：")
            lines.extend(
                "  - "
                f"`{self._escape_markdown_cell(item.get('claim_group_id', ''))}` "
                f"{self._escape_markdown_cell(item.get('label', ''))}："
                f"{self._escape_markdown_cell(item.get('issue', ''))}"
                for item in quality_gaps[:8]
            )
        unstable = diagnostics.get("unstable_data_points", [])
        if unstable:
            lines.append("- 不稳定数据点：")
            lines.extend(
                "  - "
                f"{self._escape_markdown_cell(item.get('label') or item.get('claim_id') or item.get('claim_group_id') or '')}："
                f"{self._escape_markdown_cell(item.get('issue', ''))}"
                for item in unstable[:8]
            )
        return "\n".join(lines)

    def _format_verification_requirement(self, item: Dict[str, Any]) -> str:
        required = item.get("required_check_status", "")
        if item.get("requires_primary_source"):
            return f"{required} + primary source"
        return str(required)

    def _generate_master_score_table(self, data: Dict[str, Any]) -> str:
        opinions = data.get("master_opinions", [])
        if not opinions:
            return ""

        lines = [
            "## 🏛️ 12席评分表",
            "",
            "| 大师名称 | 评分 | 信心值 | 概述 |",
            "|---|---:|---|---|",
        ]
        for opinion in opinions:
            score = opinion.get("rating", "N/A")
            confidence = self._confidence_label(opinion.get("confidence", ""))
            summary = opinion.get("score_summary") or self._fallback_score_summary(opinion)
            lines.append(
                f"| {self._escape_markdown_cell(self._master_display_name(opinion))} "
                f"| {self._escape_markdown_cell(score)}/100 "
                f"| {self._escape_markdown_cell(confidence)} "
                f"| {self._escape_markdown_cell(summary)} |"
            )
        return "\n".join(lines)

    def _fallback_score_summary(self, opinion: Dict[str, Any]) -> str:
        thesis = (opinion.get("evidence_backed_thesis") or ["已验证事实数量有限"])[0]
        confidence = str(opinion.get("confidence", "medium"))
        if confidence == "high":
            confidence_reason = "引用事实校验层级较高"
        elif confidence == "low":
            confidence_reason = opinion.get("missing_data_impact") or "关键数据仍需补齐"
        else:
            confidence_reason = opinion.get("missing_data_impact") or "部分数据仍需继续复核"
        return f"评分依据：{thesis} 信心依据：{confidence_reason}"

    def _generate_master_opinions(self, data: Dict[str, Any]) -> str:
        opinions = data.get("master_opinions", [])
        if not opinions:
            return ""

        lines: List[str] = ["## 🏛️ 12席委员会观点"]
        for opinion in opinions:
            seat_json = opinion.get("seat_json", {}) or {}
            claim_ids = (
                opinion.get("verified_claim_ids")
                or opinion.get("key_claim_ids")
                or seat_json.get("verified_claim_ids")
                or []
            )
            lines.append(f"\n### {self._master_display_name(opinion)}")
            lines.append(f"- 评分：{self._escape_markdown_cell(opinion.get('rating', 'N/A'))}/100")
            lines.append(f"- 信心值：{self._escape_markdown_cell(self._confidence_label(opinion.get('confidence', '')))}")
            if claim_ids:
                lines.append("- Claim IDs: " + ", ".join(f"`{claim_id}`" for claim_id in claim_ids))
            lines.append(f"- Persona: {opinion.get('persona_line', seat_json.get('persona_line', ''))}")
            lines.append(f"- Seat Verdict: `{opinion.get('seat_verdict', seat_json.get('seat_verdict', ''))}`")
            evidence_backed_thesis = opinion.get("evidence_backed_thesis", seat_json.get("evidence_backed_thesis", []))
            if evidence_backed_thesis:
                lines.append("- Evidence-Backed Thesis:")
                lines.extend(f"  - {item}" for item in evidence_backed_thesis)
            counter_case = opinion.get("counter_case", seat_json.get("counter_case", []))
            if counter_case:
                lines.append("- Counter Case:")
                lines.extend(f"  - {item}" for item in counter_case)
            if opinion.get("missing_data_impact"):
                lines.append(f"- Missing Data Impact: {opinion.get('missing_data_impact')}")
            watch_items = opinion.get("watch_items", seat_json.get("watch_items", []))
            if watch_items:
                lines.append("- Watch Items:")
                lines.extend(f"  - {item}" for item in watch_items)
            if opinion.get("draft_mode_behavior"):
                lines.append(f"- Draft Mode Behavior: {opinion.get('draft_mode_behavior')}")
            if opinion.get("seat_narrative"):
                lines.append("")
                lines.append(opinion.get("seat_narrative"))
            evidence_bundle = opinion.get("evidence_bundle", [])
            if evidence_bundle:
                lines.append("\n**Evidence Bundle**")
                for evidence in evidence_bundle:
                    value = f"{evidence.get('value', '')}{evidence.get('unit', '')}"
                    lines.append(
                        "- "
                        f"`{evidence.get('claim_id', '')}` {evidence.get('claim', '')} = {value} | "
                        f"来源：{evidence.get('source_name', '')} ({evidence.get('source_url', '')}) | "
                        f"时间：{evidence.get('retrieved_at', '')} | "
                        f"校验：{evidence.get('check_status', '')}"
                    )
        return "\n".join(lines)

    def _generate_debates(self, data: Dict[str, Any]) -> str:
        debates = data.get("debates", [])
        if not debates:
            return ""
        lines = ["## ⚔️ 关键分歧"]
        for debate in debates:
            lines.append(f"\n### {debate.get('topic', '')}")
            lines.append(f"- 多方：{debate.get('bull_master', '')}")
            lines.extend(f"  - {item}" for item in debate.get("bull_arguments", []))
            lines.append(f"- 空方：{debate.get('bear_master', '')}")
            lines.extend(f"  - {item}" for item in debate.get("bear_arguments", []))
            if debate.get("resolution"):
                lines.append(f"- 裁决：{debate.get('resolution')}")
            if debate.get("key_insight"):
                lines.append(f"- 关键洞见：{debate.get('key_insight')}")
        return "\n".join(lines)

    def _generate_final_verdict(self, data: Dict[str, Any]) -> str:
        if data.get("report_mode") != "formal":
            return ""
        rating = data.get("rating", "中性")
        emoji = self.RATING_EMOJIS.get(rating, "➖➖➖")
        lines = [
            "## 🏁 最终评分 / 评级 / 建议",
            f"- 综合评分：{data.get('overall_score', 'N/A')}/100",
            f"- 推荐等级：{emoji} {rating}",
        ]
        suitable_for = data.get("suitable_for", [])
        if suitable_for:
            lines.append("- 适配对象：")
            lines.extend(f"  - {item}" for item in suitable_for)
        return "\n".join(lines)

    def _generate_data_sources(self, data: Dict[str, Any]) -> str:
        sources = data.get("data_sources", [])
        if not sources:
            return ""

        lines = [
            "## 📚 数据来源附录",
            "",
            "| 来源 | URL | 时间 | 层级 | Claim Group |",
            "|------|------|------|------|------|",
        ]
        for source in sources:
            lines.append(
                f"| {self._escape_markdown_cell(source.get('source_name', ''))} "
                f"| {self._escape_markdown_cell(source.get('source_url', ''))} "
                f"| {self._escape_markdown_cell(source.get('retrieved_at', ''))} "
                f"| {self._escape_markdown_cell(source.get('source_tier', ''))} "
                f"| {self._escape_markdown_cell(source.get('claim_group_id', ''))} |"
            )
        return "\n".join(lines)

    def _generate_execution_notes(self, data: Dict[str, Any]) -> str:
        unresolved = data.get("unresolved_items", [])
        conflicted_claims = data.get("conflicted_claims", [])
        if not unresolved and not conflicted_claims:
            return ""
        lines = ["## 执行附注"]
        if conflicted_claims:
            lines.append("- 冲突 Claim ID：")
            lines.extend(f"  - `{claim_id}`" for claim_id in conflicted_claims)
        if unresolved:
            lines.append("- 未解决问题：")
            lines.extend(f"  - {item}" for item in unresolved)
        return "\n".join(lines)

    def _generate_footer(self, data: Dict[str, Any]) -> str:
        analysis_date = data.get("analysis_date", datetime.now().isoformat())
        synthesis_engine = data.get("synthesis_engine", "native_fallback")
        return (
            "---\n\n"
            f"*报告生成时间：{analysis_date}*  \n"
            f"*Synthesis Engine：{synthesis_engine}*  \n"
            "*Stock Analysis Council - Fact-First Council Workflow*"
        )
