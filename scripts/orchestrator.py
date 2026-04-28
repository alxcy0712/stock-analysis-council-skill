#!/usr/bin/env python3
"""
Stock Analysis Council - Main Orchestrator

Skill 2.0 adds:
- active template routing instead of global template injection
- formal / draft / blocked report modes
- two-stage seat output: seat_json + seat_narrative
"""

from __future__ import annotations

import asyncio
import gzip
import inspect
import json
import logging
import math
import re
import shutil
import time
import uuid
from collections import Counter, defaultdict
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Sequence


def _build_default_data_collector(
    timeout_seconds: Optional[float] = None,
    logger: Optional[Any] = None,
) -> Callable[..., Any]:
    from scripts.akshare_collector import build_akshare_collector

    normalized_timeout = 15.0
    if timeout_seconds is not None:
        try:
            normalized_timeout = max(3.0, float(timeout_seconds))
        except (TypeError, ValueError):
            normalized_timeout = 15.0
    return build_akshare_collector(timeout_seconds=normalized_timeout, logger=logger)


CHECK_STATUS_ORDER = {
    "single_checked": 1,
    "double_checked": 2,
    "triple_checked": 3,
}
VALID_SOURCE_TIERS = {"primary", "secondary", "tertiary"}
HARNESS_PROTOCOL_VERSION = "council_skill_harness_v1"
PLACEHOLDER_HOST_SNIPPETS = {
    "example.com",
    "localhost",
    "127.0.0.1",
    "placeholder",
}
BLOCKED_NEXT_STEP_HINTS = {
    "annual_report_notice_date": "修通 `annual_report_notice_date` 的主源加次源双检，优先打通 cninfo 年报公告查询。",
    "price_close": "补齐 `price_close` 的双源证据链，优先接交易所或权威行情引用。",
    "market_cap": "补齐 `market_cap` 的双源证据链，统一到同一时点的总市值口径。",
    "revenue_ttm": "补齐 `revenue_ttm` 的主源加次源证据链，统一到最新年报或 TTM 口径。",
    "net_profit_ttm": "补齐 `net_profit_ttm` 的主源加次源证据链，统一到最新年报或 TTM 口径。",
    "roe_ttm": "统一 `roe_ttm` 口径，优先固定为最新年报加权 ROE。",
    "pe_ttm": "补齐 `pe_ttm` 采集，输出同一口径的 TTM PE。",
}
TRIPLE_CHECK_FACT_TYPES: set[str] = set()
CORE_PRIMARY_FACT_TYPES = {"core_financial"}
DOUBLE_CHECK_FACT_TYPES = {
    "price",
    "market_cap",
    "core_financial",
    "valuation_input",
    "policy",
    "institutional_rating",
    "industry_event",
    "sentiment",
    "technical_signal",
}
FULL_COMMITTEE_ORDER = [
    "buffett",
    "munger",
    "klarman",
    "duan",
    "fisher",
    "lynch",
    "marks",
    "bogle",
    "retail",
    "institutional",
    "technical",
    "policy",
]
MASTER_FACT_PREFERENCES = {
    "buffett": ["profitability_roe", "cash_flow_core", "valuation_pe", "margin_gross", "market_cap"],
    "munger": ["profitability_roe", "capital_adequacy", "valuation_pe", "policy_signal"],
    "klarman": ["valuation_pb", "valuation_dividend_yield", "capital_adequacy", "asset_quality_npl"],
    "duan": ["profitability_roe", "income_revenue", "cash_flow_core", "policy_signal"],
    "fisher": ["income_revenue", "income_net_profit", "user_growth", "order_backlog", "rd_ratio"],
    "lynch": ["income_revenue", "income_net_profit", "sentiment_heat", "market_cap", "valuation_pe"],
    "marks": ["cycle_signal", "policy_signal", "valuation_pe", "inventory_level"],
    "bogle": ["valuation_dividend_yield", "valuation_pe", "index_tracking_error", "fund_size"],
    "retail": ["sentiment_heat", "technical_trend", "price_close"],
    "institutional": ["valuation_pe", "valuation_pb", "institutional_view", "income_net_profit"],
    "technical": ["technical_trend", "price_close", "spot_price", "futures_curve"],
    "policy": ["policy_signal", "regulation_update", "risk_local_gov_exposure", "risk_real_estate_exposure"],
}
MASTER_SCORE_ADJUSTMENTS = {
    "buffett": 2,
    "munger": 1,
    "klarman": -2,
    "duan": 1,
    "fisher": 2,
    "lynch": 1,
    "marks": -1,
    "bogle": -2,
    "retail": 0,
    "institutional": 1,
    "technical": 0,
    "policy": -1,
}
CLAIM_GROUP_PATTERNS = [
    ("price_close", ["price_close", "最新股价", "现价", "close"]),
    ("spot_price", ["spot_price", "现货价格"]),
    ("market_cap", ["market_cap", "市值", "总市值"]),
    ("valuation_pe", [" pe", "pe_", "市盈率", "ttm pe", "pettm"]),
    ("valuation_pb", [" pb", "pb_", "市净率", "pbttm"]),
    ("valuation_dividend_yield", ["dividend", "股息率"]),
    ("valuation_ah_premium", ["a/h", "ah", "折溢价"]),
    ("profitability_roe", ["roe"]),
    ("profitability_roa", ["roa"]),
    ("income_revenue", ["revenue", "营收"]),
    ("income_net_profit", ["net_profit", "净利润", "归母"]),
    ("margin_gross", ["gross margin", "毛利率"]),
    ("cash_flow_core", ["cash flow", "自由现金流", "现金流"]),
    ("asset_quality_npl", ["npl", "不良贷款率"]),
    ("asset_quality_provision_coverage", ["拨备覆盖率", "provision coverage"]),
    ("asset_quality_npl_formation", ["不良生成率", "npl formation"]),
    ("operations_nim", ["净息差", "nim"]),
    ("operations_cost_income", ["成本收入比", "cost income"]),
    ("capital_cet1", ["核心一级资本", "cet1"]),
    ("capital_adequacy", ["资本充足率", "capital adequacy"]),
    ("risk_real_estate_exposure", ["地产敞口", "real estate exposure"]),
    ("risk_local_gov_exposure", ["地方债", "城投", "local gov"]),
    ("regulation_update", ["监管", "regulation"]),
    ("policy_signal", ["政策", "policy"]),
    ("institutional_view", ["机构观点", "consensus", "target price"]),
    ("technical_trend", ["趋势", "trend", "support", "resistance"]),
    ("sentiment_heat", ["sentiment", "情绪", "热度"]),
    ("channel_inventory", ["库存", "渠道"]),
    ("capacity_utilization", ["产能利用率", "utilization"]),
    ("order_backlog", ["订单", "backlog", "排产"]),
    ("capex_core", ["capex", "资本开支"]),
    ("user_growth", ["用户", "活跃用户", "user"]),
    ("arpu", ["arpu"]),
    ("rd_ratio", ["研发", "r&d", "rd ratio"]),
    ("pipeline_progress", ["pipeline", "管线"]),
    ("leverage_ratio", ["杠杆", "debt", "负债率"]),
    ("inventory_level", ["库存水平", "inventory level"]),
    ("cycle_signal", ["周期", "cycle"]),
    ("fund_size", ["基金规模", "aum"]),
    ("index_tracking_error", ["tracking error", "跟踪误差"]),
    ("futures_curve", ["期货曲线", "curve"]),
    ("insurance_nbv", ["nbv", "新业务价值"]),
    ("insurance_nbv_margin", ["新业务价值率", "nbv margin"]),
    ("insurance_investment_yield", ["投资收益率"]),
    ("insurance_solvency", ["偿付能力"]),
    ("broker_margin_balance", ["两融余额"]),
    ("broker_ib_mix", ["投行", "资本中介", "经纪"]),
]


@dataclass
class EvidenceLedgerEntry:
    evidence_id: str
    claim_id: str
    metric_key: str
    claim_group_id: str
    label: str
    claim: str
    value: str
    unit: str = ""
    fact_type: str = "other"
    source_name: str = ""
    source_url: str = ""
    retrieved_at: str = ""
    source_tier: str = "secondary"
    confidence: str = "medium"
    is_primary_source: bool = False


@dataclass
class FactRecord:
    claim_id: str
    metric_key: str
    claim_group_id: str
    gate_rule_id: str
    label: str
    claim: str
    value: str
    unit: str = ""
    fact_type: str = "other"
    status: str = "insufficient"  # verified / insufficient / conflicted
    required_check_status: str = "double_checked"
    actual_check_status: str = "single_checked"
    requires_primary_source: bool = False
    has_primary_source: bool = False
    usable_in_formal: bool = False
    evidence_ids: List[str] = field(default_factory=list)
    evidence_count: int = 0
    source_tiers: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


@dataclass
class VerificationSummary:
    total_facts: int = 0
    verified_facts: int = 0
    insufficient_facts: int = 0
    conflicted_facts: int = 0
    critical_failures: List[str] = field(default_factory=list)
    invalid_evidence_reasons: List[str] = field(default_factory=list)
    conflicted_claim_ids: List[str] = field(default_factory=list)
    insufficient_claim_ids: List[str] = field(default_factory=list)
    publishable: bool = False


@dataclass
class FactPacket:
    packet_id: str
    symbol: str
    stock_name: str
    generated_at: str
    facts: List[FactRecord] = field(default_factory=list)
    evidence_ledger: List[EvidenceLedgerEntry] = field(default_factory=list)
    verification_summary: VerificationSummary = field(default_factory=VerificationSummary)
    unresolved_items: List[str] = field(default_factory=list)
    frozen: bool = False
    asset_class: str = "equity"
    sector_id: str = "generic_equity"
    active_template_id: str = ""
    active_context_ids: List[str] = field(default_factory=list)

    @property
    def facts_by_claim_id(self) -> Dict[str, FactRecord]:
        return {fact.claim_id: fact for fact in self.facts}

    @property
    def verified_facts(self) -> List[FactRecord]:
        return [fact for fact in self.facts if fact.status == "verified"]

    @property
    def evidence_by_claim_id(self) -> Dict[str, List[EvidenceLedgerEntry]]:
        grouped: Dict[str, List[EvidenceLedgerEntry]] = defaultdict(list)
        for entry in self.evidence_ledger:
            grouped[entry.claim_id].append(entry)
        return grouped


@dataclass
class ActiveTemplate:
    template_id: str
    asset_class: str
    display_name: str
    global_protocol_id: str
    asset_class_base_id: str
    sector_override_id: str
    required_claim_groups: List[str]
    quality_claim_groups: List[str]
    optional_claim_groups: List[str]
    blocked_if_missing: List[str]
    formal_only_sections: List[str]
    seat_weight_profile: str
    loaded_context_ids: List[str]
    context_text: str


@dataclass
class TemplateAssessment:
    formal_ready: bool
    missing_required_claim_groups: List[str] = field(default_factory=list)
    missing_quality_claim_groups: List[str] = field(default_factory=list)
    missing_blocked_claim_groups: List[str] = field(default_factory=list)
    usable_formal_claim_groups: List[str] = field(default_factory=list)
    usable_quality_claim_groups: List[str] = field(default_factory=list)
    draft_reasons: List[str] = field(default_factory=list)
    blocked_reasons: List[str] = field(default_factory=list)


@dataclass
class AgentRunState:
    master_id: str
    run_id: str
    session_key: str
    status: str = "pending"  # pending / running / completed / failed
    deadline_at: str = ""
    retry_count: int = 0
    error_message: str = ""
    raw_output: Optional[Dict[str, Any]] = None


@dataclass
class MasterOpinion:
    master_id: str
    master_name: str
    philosophy: str
    rating: int
    confidence: str
    seat_verdict: str
    persona_line: str
    verified_claim_ids: List[str]
    evidence_backed_thesis: List[str]
    counter_case: List[str]
    missing_data_impact: str
    watch_items: List[str]
    draft_mode_behavior: str
    seat_narrative: str
    verification_status: str = "single_checked"
    quote: str = ""
    evidence_bundle: List[Dict[str, Any]] = field(default_factory=list)
    key_points: List[str] = field(default_factory=list)
    concerns: List[str] = field(default_factory=list)
    schema_valid: bool = True
    raw_output: Dict[str, Any] = field(default_factory=dict)

    @property
    def thesis(self) -> str:
        return "；".join(self.evidence_backed_thesis)

    @property
    def anti_thesis(self) -> str:
        return "；".join(self.counter_case)

    @property
    def key_claim_ids(self) -> List[str]:
        return self.verified_claim_ids

    @property
    def risks(self) -> List[str]:
        return self.concerns

    @property
    def catalysts(self) -> List[str]:
        return self.watch_items

    @property
    def omitted_claims(self) -> List[str]:
        return []


@dataclass
class DebateRound:
    topic: str
    bull_opinion: MasterOpinion
    bear_opinion: MasterOpinion
    bull_arguments: List[str]
    bear_arguments: List[str]
    bull_challenges: List[str]
    bear_challenges: List[str]
    resolution: Optional[str]
    key_insight: str = ""


@dataclass
class AnalysisReport:
    symbol: str
    stock_name: str
    analysis_date: str
    pipeline_status: str
    report_mode: str  # formal / draft / blocked
    publishable: bool
    score_available: bool
    fact_packet_id: str
    active_template_id: str
    active_context_ids: List[str]
    asset_class: str
    overall_score: Optional[int]
    rating: str
    rating_emoji: str
    master_opinions: List[MasterOpinion]
    debates: List[DebateRound]
    consensus_factors: List[str]
    disagreement_factors: List[str]
    risk_warnings: List[str]
    suitable_for: List[str]
    verified_facts: List[FactRecord] = field(default_factory=list)
    verification_summary: VerificationSummary = field(default_factory=VerificationSummary)
    data_sources: List[Dict[str, Any]] = field(default_factory=list)
    collector_diagnostics: List[Dict[str, Any]] = field(default_factory=list)
    collector_diagnostics_summary: Dict[str, Any] = field(default_factory=dict)
    unresolved_items: List[str] = field(default_factory=list)
    missing_masters: List[str] = field(default_factory=list)
    conflicted_claims: List[str] = field(default_factory=list)
    missing_critical_claim_groups: List[str] = field(default_factory=list)
    quality_data_gaps: List[str] = field(default_factory=list)
    blocked_reasons: List[str] = field(default_factory=list)
    agent_runs: List[AgentRunState] = field(default_factory=list)
    synthesis_engine: str = "native_fallback"
    release_gate_passed: bool = False
    report_url: Optional[str] = None
    score_label: str = "综合评分"
    score_confidence: str = "medium"
    score_explanation: str = ""


@dataclass
class AnalysisRunContext:
    run_id: str
    symbol: str
    stock_name: str
    started_at: str
    started_monotonic: float
    deadline_monotonic: Optional[float]
    max_time_seconds: Optional[float]


CURRENT_RUN_CONTEXT: ContextVar[Optional[AnalysisRunContext]] = ContextVar(
    "stock_analysis_council_run_context",
    default=None,
)


def _ensure_datetime_text(value: str) -> bool:
    if not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _normalize_text_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isfinite(value):
            return f"{value:.6f}".rstrip("0").rstrip(".")
        return ""
    return str(value).strip()


def _parse_numeric(value: str) -> Optional[float]:
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _extract_numeric_tokens(text: str) -> List[str]:
    return re.findall(r"-?\d+(?:\.\d+)?", text.replace(",", ""))


def _dedupe_preserve_order(items: Iterable[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _dedupe_preserve_order_dicts(items: Iterable[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    ordered: List[Dict[str, str]] = []
    for item in items:
        key = tuple(sorted((str(k), str(v)) for k, v in item.items()))
        if key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    return ordered


class CouncilOrchestrator:
    """Fact-first orchestrator with active-template compilation."""

    def __init__(
        self,
        masters: str | List[str] = "all",
        debate_rounds: int = 2,
        output_format: str = "feishu_doc",
        debate_threshold: int = 20,
        max_concurrent_agents: int = 4,
        max_agent_retries: int = 1,
        enforce_full_committee: bool = True,
        report_dir: str = "reports",
        max_time_seconds: Optional[float] = 600.0,
        collector_timeout_seconds: Optional[float] = 45.0,
        agent_timeout_seconds: Optional[float] = 90.0,
        synthesis_timeout_seconds: Optional[float] = 20.0,
        publisher_timeout_seconds: Optional[float] = 20.0,
        heartbeat_interval_seconds: Optional[float] = 10.0,
        log_dir: str = "logs",
        log_level: str = "INFO",
        log_compress_after_days: int = 3,
        log_backup_days: int = 14,
        data_collector: Optional[Callable[..., Awaitable[Any] | Any]] = None,
        subagent_runner: Optional[Callable[..., Awaitable[Any] | Any]] = None,
        harness_synthesizer: Optional[Callable[..., Awaitable[Dict[str, Any]] | Dict[str, Any]]] = None,
        feishu_publisher: Optional[Callable[..., Awaitable[Dict[str, Any]] | Dict[str, Any]]] = None,
        progress_callback: Optional[Callable[..., Awaitable[Any] | Any]] = None,
        evidence_providers: Optional[Sequence[Callable[..., Awaitable[Any] | Any]]] = None,
        evidence_override_path: Optional[str] = None,
    ):
        self.masters = masters
        self.debate_rounds = debate_rounds
        self.output_format = output_format
        self.debate_threshold = debate_threshold
        self.max_concurrent_agents = max(1, max_concurrent_agents)
        self.max_agent_retries = max(0, max_agent_retries)
        self.enforce_full_committee = enforce_full_committee
        self.report_dir = report_dir
        self.max_time_seconds = max_time_seconds
        self.collector_timeout_seconds = collector_timeout_seconds
        self.agent_timeout_seconds = agent_timeout_seconds
        self.synthesis_timeout_seconds = synthesis_timeout_seconds
        self.publisher_timeout_seconds = publisher_timeout_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.log_dir = log_dir
        self.log_level = log_level
        self.log_compress_after_days = max(0, int(log_compress_after_days))
        self.log_backup_days = max(0, int(log_backup_days))
        self.subagent_runner = subagent_runner
        self.harness_synthesizer = harness_synthesizer
        self.feishu_publisher = feishu_publisher
        self.progress_callback = progress_callback
        self.evidence_providers = list(evidence_providers or [])
        self.evidence_override_path = evidence_override_path
        if evidence_override_path:
            self.evidence_providers.append(self._load_evidence_override)

        self.log_file_path = Path(self.log_dir) / "stock_analysis_council.log"
        self.logger = self._configure_logger()
        self._maintain_log_files()
        self.data_collector = data_collector
        self.using_default_data_collector = False
        if self.data_collector is None:
            self.data_collector = self._resolve_default_data_collector()
            self.using_default_data_collector = self.data_collector is not None

        self.weights = self._load_weights()
        self.master_configs = self._load_master_configs()
        self.template_registry = self._load_template_registry()

    async def analyze(
        self,
        symbol: str,
        stock_name: Optional[str] = None,
        collected_data: Optional[Dict[str, Any]] = None,
        fact_packet: Optional[FactPacket | Dict[str, Any]] = None,
        asset_metadata: Optional[Dict[str, Any]] = None,
    ) -> AnalysisReport:
        symbol, stock_name = self.resolve_analysis_target(symbol, stock_name)
        self._maintain_log_files()
        normalized_max_time = self._normalize_timeout(self.max_time_seconds)
        run_context = AnalysisRunContext(
            run_id=f"run-{uuid.uuid4().hex[:10]}",
            symbol=symbol,
            stock_name=stock_name,
            started_at=datetime.now().isoformat(),
            started_monotonic=time.monotonic(),
            deadline_monotonic=(
                time.monotonic() + normalized_max_time
                if normalized_max_time is not None
                else None
            ),
            max_time_seconds=normalized_max_time,
        )
        token = CURRENT_RUN_CONTEXT.set(run_context)
        try:
            if normalized_max_time is not None:
                try:
                    return await asyncio.wait_for(
                        self._analyze_inner(
                            symbol=symbol,
                            stock_name=stock_name,
                            collected_data=collected_data,
                            fact_packet=fact_packet,
                            asset_metadata=asset_metadata,
                        ),
                        timeout=normalized_max_time,
                    )
                except asyncio.TimeoutError:
                    reason = (
                        f"infrastructure failure: analysis exceeded max_time "
                        f"{normalized_max_time:g}s"
                    )
                    await self._emit_progress(
                        "analysis_timed_out",
                        f"{symbol} analysis exceeded max_time {normalized_max_time:g}s",
                        symbol=symbol,
                        max_time_seconds=normalized_max_time,
                    )
                    return self._build_blocked_report(
                        symbol=symbol,
                        stock_name=stock_name,
                        reason=reason,
                        asset_metadata=asset_metadata,
                    )
            return await self._analyze_inner(
                symbol=symbol,
                stock_name=stock_name,
                collected_data=collected_data,
                fact_packet=fact_packet,
                asset_metadata=asset_metadata,
            )
        finally:
            CURRENT_RUN_CONTEXT.reset(token)

    async def _analyze_inner(
        self,
        symbol: str,
        stock_name: str,
        collected_data: Optional[Dict[str, Any]],
        fact_packet: Optional[FactPacket | Dict[str, Any]],
        asset_metadata: Optional[Dict[str, Any]],
    ) -> AnalysisReport:
        await self._emit_progress(
            "analysis_started",
            f"{symbol} analysis started",
            symbol=symbol,
            stock_name=stock_name,
        )

        await self._emit_progress("collect_started", f"{symbol} collecting and freezing fact packet", symbol=symbol)
        packet, metadata, collector_diagnostics, collector_diagnostics_summary = await self._collect_data(
            symbol,
            stock_name,
            collected_data,
            fact_packet,
            asset_metadata,
        )
        collect_stage = "collect_completed"
        collect_message = f"{symbol} fact packet ready with {len(packet.verified_facts)} verified facts"
        if any(item.startswith("infrastructure failure:") for item in packet.unresolved_items):
            collect_stage = "collect_degraded"
            collect_message = f"{symbol} fact packet unavailable, continuing in blocked-safe mode"
        elif not packet.verified_facts and packet.unresolved_items:
            collect_message = (
                f"{symbol} fact packet ready with 0 verified facts; "
                f"council fanout will skip until at least one claim is verified"
            )
        if collector_diagnostics_summary.get("error_count") or collector_diagnostics_summary.get("fallback_count"):
            collect_message += (
                f"; collector_errors={collector_diagnostics_summary.get('error_count', 0)}"
                f"; collector_fallbacks={collector_diagnostics_summary.get('fallback_count', 0)}"
            )
        await self._emit_progress(
            collect_stage,
            collect_message,
            symbol=symbol,
            fact_packet_id=packet.packet_id,
            verified_facts=len(packet.verified_facts),
            unresolved_items=packet.unresolved_items[:5],
            council_will_skip=not packet.verified_facts,
            top_blockers=packet.unresolved_items[:3],
            collector_diagnostics_summary=collector_diagnostics_summary,
            collector_diagnostics_preview=collector_diagnostics[:3],
        )

        active_template = self._compile_active_template(symbol, stock_name, metadata)
        packet.asset_class = active_template.asset_class
        packet.sector_id = active_template.sector_override_id
        packet.active_template_id = active_template.template_id
        packet.active_context_ids = active_template.loaded_context_ids

        template_assessment = self._evaluate_template_packet(packet, active_template)
        await self._emit_progress(
            "template_compiled",
            f"{symbol} active template {active_template.template_id} compiled",
            symbol=symbol,
            active_template_id=active_template.template_id,
            active_context_ids=active_template.loaded_context_ids,
            formal_ready=template_assessment.formal_ready,
        )

        await self._emit_progress("council_started", f"{symbol} running 12-seat council", symbol=symbol)
        opinions, agent_runs = await self._gather_master_opinions(packet, active_template, template_assessment)

        await self._emit_progress("debates_started", f"{symbol} building grounded debates", symbol=symbol)
        debates = await self._conduct_debates(opinions)

        await self._emit_progress("report_started", f"{symbol} synthesizing report", symbol=symbol)
        report = await self._build_report(
            packet=packet,
            active_template=active_template,
            template_assessment=template_assessment,
            opinions=opinions,
            agent_runs=agent_runs,
            debates=debates,
            collector_diagnostics=collector_diagnostics,
            collector_diagnostics_summary=collector_diagnostics_summary,
        )

        if self.output_format in {"feishu_doc", "markdown_doc"}:
            await self._emit_progress("publish_started", f"{symbol} rendering report output", symbol=symbol)
            report.report_url = await self._generate_report_document(report)

        blocked_diagnostics = self._build_blocked_diagnostics(report) if report.report_mode == "blocked" else {}
        draft_diagnostics = self._build_draft_diagnostics(report) if report.report_mode == "draft" else {}
        completion_message = f"{symbol} analysis completed as {report.report_mode}"
        if blocked_diagnostics.get("summary"):
            completion_message = f"{completion_message}; {blocked_diagnostics['summary']}"
        await self._emit_progress(
            "analysis_completed",
            completion_message,
            symbol=symbol,
            report_mode=report.report_mode,
            rating=report.rating,
            overall_score=report.overall_score,
            score_label=report.score_label,
            score_confidence=report.score_confidence,
            release_gate_passed=report.release_gate_passed,
            report_url=report.report_url or "",
            verified_facts=len(report.verified_facts),
            blocked_reasons=report.blocked_reasons[:5],
            missing_masters=report.missing_masters[:5],
            blocked_diagnostics=blocked_diagnostics,
            draft_diagnostics=draft_diagnostics,
        )
        return report

    def build_fact_packet(
        self,
        symbol: str,
        stock_name: str,
        evidence_entries: Sequence[EvidenceLedgerEntry | Dict[str, Any]],
        asset_metadata: Optional[Dict[str, Any]] = None,
    ) -> FactPacket:
        packet_id = f"fact-packet-{uuid.uuid4().hex[:12]}"
        normalized_entries: List[EvidenceLedgerEntry] = []
        invalid_reasons: List[str] = []

        for index, raw_entry in enumerate(evidence_entries):
            try:
                normalized_entries.append(self._normalize_evidence_entry(raw_entry, index))
            except ValueError as exc:
                invalid_reasons.append(str(exc))

        facts: List[FactRecord] = []
        grouped: Dict[str, List[EvidenceLedgerEntry]] = defaultdict(list)
        for entry in normalized_entries:
            grouped[entry.claim_id].append(entry)

        conflicted_claim_ids: List[str] = []
        insufficient_claim_ids: List[str] = []
        critical_failures: List[str] = []

        for claim_id, entries in grouped.items():
            fact = self._reconcile_fact_record(claim_id, entries)
            facts.append(fact)
            if fact.status == "conflicted":
                conflicted_claim_ids.append(claim_id)
                critical_failures.append(self._format_fact_failure(fact, entries))
            elif fact.status == "insufficient":
                insufficient_claim_ids.append(claim_id)
                critical_failures.append(self._format_fact_failure(fact, entries))

        verification_summary = VerificationSummary(
            total_facts=len(facts),
            verified_facts=len([fact for fact in facts if fact.status == "verified"]),
            insufficient_facts=len(insufficient_claim_ids),
            conflicted_facts=len(conflicted_claim_ids),
            critical_failures=critical_failures,
            invalid_evidence_reasons=invalid_reasons,
            conflicted_claim_ids=conflicted_claim_ids,
            insufficient_claim_ids=insufficient_claim_ids,
            publishable=(
                not invalid_reasons
                and not conflicted_claim_ids
                and not insufficient_claim_ids
                and any(fact.status == "verified" for fact in facts)
            ),
        )

        metadata = asset_metadata or {}
        asset_class = _normalize_text_value(metadata.get("asset_class")) or "equity"
        sector_id = _normalize_text_value(metadata.get("sector_override_id")) or _normalize_text_value(metadata.get("sector_id")) or "generic_equity"

        unresolved_items = _dedupe_preserve_order(invalid_reasons + critical_failures)
        return FactPacket(
            packet_id=packet_id,
            symbol=symbol,
            stock_name=stock_name,
            generated_at=datetime.now().isoformat(),
            facts=sorted(facts, key=lambda item: item.claim_id),
            evidence_ledger=normalized_entries,
            verification_summary=verification_summary,
            unresolved_items=unresolved_items,
            frozen=True,
            asset_class=asset_class,
            sector_id=sector_id,
        )

    def _format_fact_failure(
        self,
        fact: FactRecord,
        entries: Sequence[EvidenceLedgerEntry],
    ) -> str:
        unique_sources = _dedupe_preserve_order(
            entry.source_name or entry.source_url or f"source_{index + 1}"
            for index, entry in enumerate(entries)
        )
        unique_values = _dedupe_preserve_order(
            f"{entry.value}{entry.unit}".strip()
            for entry in entries
            if str(entry.value).strip()
        )
        detail_parts = [
            f"source_count={fact.evidence_count}",
            f"actual={fact.actual_check_status}",
            f"required={fact.required_check_status}",
            f"has_primary={fact.has_primary_source}",
        ]
        if unique_sources:
            detail_parts.append(f"sources={', '.join(unique_sources[:3])}")
        if unique_values:
            detail_parts.append(f"values={', '.join(unique_values[:3])}")
        if fact.status == "conflicted":
            return f"{fact.claim_id}: claim values conflict across sources ({'; '.join(detail_parts)})"
        return (
            f"{fact.claim_id}: requires {fact.required_check_status}"
            f"{' with primary source' if fact.requires_primary_source else ''}"
            f" ({'; '.join(detail_parts)})"
        )

    async def _collect_data(
        self,
        symbol: str,
        stock_name: str,
        collected_data: Optional[Dict[str, Any]],
        fact_packet: Optional[FactPacket | Dict[str, Any]],
        asset_metadata: Optional[Dict[str, Any]],
    ) -> tuple[FactPacket, Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
        if isinstance(fact_packet, FactPacket):
            metadata = asset_metadata or {
                "asset_class": fact_packet.asset_class,
                "sector_override_id": fact_packet.sector_id,
            }
            return fact_packet, metadata, [], {}

        if isinstance(fact_packet, dict):
            metadata = asset_metadata or fact_packet.get("asset_metadata", {})
            collector_diagnostics = self._normalize_collector_diagnostics(
                fact_packet.get("collector_diagnostics", [])
            )
            collector_diagnostics_summary = self._summarize_collector_diagnostics(
                collector_diagnostics,
                fact_packet.get("collector_diagnostics_summary", {}),
            )
            packet = self.build_fact_packet(
                symbol=symbol,
                stock_name=stock_name,
                evidence_entries=fact_packet.get("evidence_entries", fact_packet.get("evidence_ledger", [])),
                asset_metadata=metadata,
            )
            self._log_collector_diagnostics(symbol, collector_diagnostics, collector_diagnostics_summary)
            return packet, metadata, collector_diagnostics, collector_diagnostics_summary

        if collected_data:
            metadata = asset_metadata or collected_data.get("asset_metadata", {})
            collector_diagnostics = self._normalize_collector_diagnostics(
                collected_data.get("collector_diagnostics", [])
            )
            collector_diagnostics_summary = self._summarize_collector_diagnostics(
                collector_diagnostics,
                collected_data.get("collector_diagnostics_summary", {}),
            )
            packet = self.build_fact_packet(
                symbol=symbol,
                stock_name=stock_name,
                evidence_entries=collected_data.get("evidence_entries", collected_data.get("evidence_ledger", [])),
                asset_metadata=metadata,
            )
            self._log_collector_diagnostics(symbol, collector_diagnostics, collector_diagnostics_summary)
            return packet, metadata, collector_diagnostics, collector_diagnostics_summary

        if self.data_collector:
            provider_payloads: List[Any] = []
            try:
                collected = await self._call_with_timeout(
                    self.data_collector,
                    timeout_seconds=self.collector_timeout_seconds,
                    timeout_label="data collector",
                    timeout_stage="collector",
                    context_attempt=0,
                    symbol=symbol,
                    stock_name=stock_name,
                )
            except Exception as exc:
                message = f"infrastructure failure: data collection failed: {exc}"
                await self._emit_progress(
                    "collect_failed",
                    f"{symbol} data collection failed: {exc}",
                    symbol=symbol,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                provider_payloads.append(
                    {
                        "evidence_entries": [],
                        "collector_diagnostics": [
                            {
                                "stage": "data_collector",
                                "level": "error",
                                "error_type": type(exc).__name__,
                                "error_message": message,
                            }
                        ],
                    }
                )
            else:
                provider_payloads.append(collected)

            provider_payloads.extend(
                await self._collect_extra_evidence_provider_payloads(symbol, stock_name)
            )
            return self._build_packet_from_provider_payloads(
                symbol=symbol,
                stock_name=stock_name,
                payloads=provider_payloads,
                asset_metadata=asset_metadata,
            )

        if self.evidence_providers:
            provider_payloads = await self._collect_extra_evidence_provider_payloads(symbol, stock_name)
            return self._build_packet_from_provider_payloads(
                symbol=symbol,
                stock_name=stock_name,
                payloads=provider_payloads,
                asset_metadata=asset_metadata,
            )

        packet = FactPacket(
            packet_id=f"fact-packet-{uuid.uuid4().hex[:12]}",
            symbol=symbol,
            stock_name=stock_name,
            generated_at=datetime.now().isoformat(),
            facts=[],
            evidence_ledger=[],
            verification_summary=VerificationSummary(
                publishable=False,
                invalid_evidence_reasons=["No data collector or replay fact packet provided"],
            ),
            unresolved_items=["No data collector or replay fact packet provided"],
            frozen=True,
        )
        return packet, asset_metadata or {}, [], {}

    async def _collect_extra_evidence_provider_payloads(
        self,
        symbol: str,
        stock_name: str,
    ) -> List[Any]:
        payloads: List[Any] = []
        for index, provider in enumerate(self.evidence_providers):
            provider_name = getattr(provider, "__name__", f"evidence_provider_{index + 1}")
            try:
                payload = await self._call_with_timeout(
                    provider,
                    timeout_seconds=self.collector_timeout_seconds,
                    timeout_label=provider_name,
                    timeout_stage="collector",
                    context_attempt=0,
                    symbol=symbol,
                    stock_name=stock_name,
                )
                payloads.append(payload)
            except Exception as exc:
                payloads.append(
                    {
                        "evidence_entries": [],
                        "collector_diagnostics": [
                            {
                                "stage": provider_name,
                                "level": "error",
                                "error_type": type(exc).__name__,
                                "error_message": str(exc),
                            }
                        ],
                    }
                )
        return payloads

    def _build_packet_from_provider_payloads(
        self,
        symbol: str,
        stock_name: str,
        payloads: Sequence[Any],
        asset_metadata: Optional[Dict[str, Any]],
    ) -> tuple[FactPacket, Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
        evidence_entries: List[Any] = []
        diagnostics: List[Dict[str, Any]] = []
        metadata: Dict[str, Any] = dict(asset_metadata or {})
        invalid_payloads: List[str] = []
        fallback_summary: Dict[str, Any] = {}

        for index, payload in enumerate(payloads):
            if isinstance(payload, FactPacket):
                if not metadata:
                    metadata = {
                        "asset_class": payload.asset_class,
                        "sector_override_id": payload.sector_id,
                    }
                evidence_entries.extend(payload.evidence_ledger)
                continue
            if not isinstance(payload, dict):
                invalid_payloads.append(f"provider[{index}] returned invalid payload")
                continue
            provider_metadata = payload.get("asset_metadata")
            if isinstance(provider_metadata, dict):
                for key, value in provider_metadata.items():
                    if value and key not in metadata:
                        metadata[key] = value
            evidence_entries.extend(payload.get("evidence_entries", payload.get("evidence_ledger", [])) or [])
            diagnostics.extend(self._normalize_collector_diagnostics(payload.get("collector_diagnostics", [])))
            summary = payload.get("collector_diagnostics_summary", {})
            if isinstance(summary, dict) and summary:
                fallback_summary = self._merge_collector_summaries(fallback_summary, summary)

        for message in invalid_payloads:
            diagnostics.append(
                {
                    "stage": "evidence_provider_payload",
                    "level": "error",
                    "error_type": "InvalidPayload",
                    "error_message": message,
                }
            )

        if evidence_entries:
            packet = self.build_fact_packet(
                symbol=symbol,
                stock_name=stock_name,
                evidence_entries=self._dedupe_raw_evidence_entries(evidence_entries),
                asset_metadata=metadata,
            )
            summary = self._summarize_collector_diagnostics(diagnostics, fallback_summary)
            self._log_collector_diagnostics(symbol, diagnostics, summary)
            return packet, metadata, diagnostics, summary

        provider_error_messages = [
            item.get("error_message", "")
            for item in diagnostics
            if isinstance(item, dict) and item.get("level") == "error" and item.get("error_message")
        ]
        message = (
            provider_error_messages[0]
            if provider_error_messages
            else "infrastructure failure: no evidence entries returned by configured providers"
        )
        diagnostics.append(
            {
                "stage": "evidence_provider_payload",
                "level": "error",
                "error_type": "EmptyEvidence",
                "error_message": message,
            }
        )
        summary = self._summarize_collector_diagnostics(diagnostics, fallback_summary)
        self._log_collector_diagnostics(symbol, diagnostics, summary)
        return self._build_failed_fact_packet(symbol, stock_name, message), metadata, diagnostics, summary

    def _merge_collector_summaries(
        self,
        left: Dict[str, Any],
        right: Dict[str, Any],
    ) -> Dict[str, Any]:
        merged = dict(left)
        for key in ("total_count", "error_count", "warning_count", "fallback_count"):
            merged[key] = int(merged.get(key, 0) or 0) + int(right.get(key, 0) or 0)
        top_errors = list(merged.get("top_errors", []) or [])
        top_errors.extend(right.get("top_errors", []) or [])
        if top_errors:
            merged["top_errors"] = top_errors[:5]
        return merged

    def _dedupe_raw_evidence_entries(self, entries: Sequence[Any]) -> List[Any]:
        deduped: List[Any] = []
        seen = set()
        for entry in entries:
            if isinstance(entry, EvidenceLedgerEntry):
                key = (
                    entry.claim_id,
                    entry.value,
                    entry.unit,
                    entry.source_name,
                    entry.source_url,
                    entry.retrieved_at,
                )
            elif isinstance(entry, dict):
                key = (
                    entry.get("claim_id"),
                    entry.get("value"),
                    entry.get("unit"),
                    entry.get("source_name"),
                    entry.get("source_url"),
                    entry.get("retrieved_at"),
                )
            else:
                key = ("invalid", id(entry))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(entry)
        return deduped

    def _load_evidence_override(self, **_: Any) -> Dict[str, Any]:
        if not self.evidence_override_path:
            return {"evidence_entries": []}
        override_path = Path(self.evidence_override_path)
        raw_text = override_path.read_text(encoding="utf-8")
        if override_path.suffix.lower() == ".json":
            payload = json.loads(raw_text)
            if isinstance(payload, list):
                evidence_entries = payload
                asset_metadata: Dict[str, Any] = {}
            elif isinstance(payload, dict):
                evidence_entries = payload.get("evidence_entries", payload.get("evidence_ledger", []))
                asset_metadata = payload.get("asset_metadata", {}) if isinstance(payload.get("asset_metadata"), dict) else {}
            else:
                evidence_entries = []
                asset_metadata = {}
        else:
            raise ValueError("evidence_override_path currently supports JSON files")
        return {
            "asset_metadata": asset_metadata,
            "evidence_entries": evidence_entries,
            "collector_diagnostics": [
                {
                    "stage": "evidence_override_loaded",
                    "level": "info",
                    "message": f"loaded {len(evidence_entries)} evidence entries from {override_path}",
                }
            ],
        }

    def _normalize_collector_diagnostics(self, diagnostics: Any) -> List[Dict[str, Any]]:
        if not isinstance(diagnostics, list):
            return []
        normalized: List[Dict[str, Any]] = []
        for item in diagnostics:
            if isinstance(item, dict):
                normalized.append(item)
        return normalized

    def _summarize_collector_diagnostics(
        self,
        diagnostics: Sequence[Dict[str, Any]],
        summary: Any,
    ) -> Dict[str, Any]:
        if isinstance(summary, dict) and summary:
            return dict(summary)
        errors = [item for item in diagnostics if item.get("level") == "error"]
        warnings = [item for item in diagnostics if item.get("level") == "warning"]
        return {
            "total_count": len(diagnostics),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "fallback_count": len(
                [item for item in diagnostics if item.get("stage") == "collector_fallback_used"]
            ),
            "top_errors": [
                {
                    "stage": item.get("stage", ""),
                    "error_type": item.get("error_type", ""),
                    "error_message": item.get("error_message", ""),
                }
                for item in errors[:5]
            ],
        }

    def _log_collector_diagnostics(
        self,
        symbol: str,
        diagnostics: Sequence[Dict[str, Any]],
        summary: Dict[str, Any],
    ) -> None:
        if not diagnostics and not summary:
            return
        run_context = self._current_run_context()
        event = {
            "stage": "collector_diagnostics_summary",
            "message": f"{symbol} collector diagnostics captured",
            "timestamp": datetime.now().isoformat(),
            "symbol": symbol,
            "collector_diagnostics_summary": summary,
            "collector_diagnostics_preview": list(diagnostics[:5]),
        }
        if run_context:
            event["run_id"] = run_context.run_id
        self.logger.info(json.dumps(event, ensure_ascii=False, sort_keys=True))

    def _normalize_evidence_entry(
        self,
        raw_entry: EvidenceLedgerEntry | Dict[str, Any],
        index: int,
    ) -> EvidenceLedgerEntry:
        if isinstance(raw_entry, EvidenceLedgerEntry):
            entry = raw_entry
        else:
            claim_id = _normalize_text_value(raw_entry.get("claim_id"))
            metric_key = _normalize_text_value(raw_entry.get("metric_key")) or claim_id
            label = _normalize_text_value(raw_entry.get("label")) or metric_key or claim_id
            claim = _normalize_text_value(raw_entry.get("claim")) or label
            value = _normalize_text_value(raw_entry.get("value"))
            source_url = _normalize_text_value(raw_entry.get("source_url"))
            source_tier = _normalize_text_value(raw_entry.get("source_tier")) or self._infer_source_tier(source_url)
            claim_group_id = _normalize_text_value(raw_entry.get("claim_group_id")) or self._infer_claim_group(metric_key, label, claim, raw_entry.get("fact_type"))
            if source_tier not in VALID_SOURCE_TIERS:
                raise ValueError(f"evidence[{index}] invalid source_tier: {source_tier}")
            entry = EvidenceLedgerEntry(
                evidence_id=_normalize_text_value(raw_entry.get("evidence_id")) or f"evidence-{index + 1}",
                claim_id=claim_id,
                metric_key=metric_key,
                claim_group_id=claim_group_id,
                label=label,
                claim=claim,
                value=value,
                unit=_normalize_text_value(raw_entry.get("unit")),
                fact_type=_normalize_text_value(raw_entry.get("fact_type")) or "other",
                source_name=_normalize_text_value(raw_entry.get("source_name")),
                source_url=source_url,
                retrieved_at=_normalize_text_value(raw_entry.get("retrieved_at")),
                source_tier=source_tier,
                confidence=_normalize_text_value(raw_entry.get("confidence")) or "medium",
                is_primary_source=bool(raw_entry.get("is_primary_source")) or source_tier == "primary",
            )

        if not entry.claim_id:
            raise ValueError(f"evidence[{index}] missing claim_id")
        if not entry.value:
            raise ValueError(f"evidence[{index}] missing value for claim {entry.claim_id}")
        if not entry.source_name:
            raise ValueError(f"evidence[{index}] missing source_name for claim {entry.claim_id}")
        if not self._is_valid_source_url(entry.source_url):
            raise ValueError(f"evidence[{index}] invalid source_url for claim {entry.claim_id}: {entry.source_url}")
        if not _ensure_datetime_text(entry.retrieved_at):
            raise ValueError(f"evidence[{index}] invalid retrieved_at for claim {entry.claim_id}: {entry.retrieved_at}")
        if not entry.claim_group_id:
            entry.claim_group_id = "other"
        return entry

    def _reconcile_fact_record(self, claim_id: str, entries: Sequence[EvidenceLedgerEntry]) -> FactRecord:
        sample = entries[0]
        required_check_status, requires_primary_source = self._required_verification_for_fact_type(sample.fact_type)
        normalized_values = {_normalize_text_value(entry.value) for entry in entries}
        unique_sources = {(entry.source_name, entry.source_url) for entry in entries}
        source_tiers = sorted({entry.source_tier for entry in entries})
        has_primary_source = any(entry.is_primary_source or entry.source_tier == "primary" for entry in entries)
        actual_check_status = self._calculate_check_status(len(unique_sources), has_primary_source)
        notes: List[str] = []

        if len(normalized_values) > 1:
            status = "conflicted"
            notes.append("source values diverge")
            resolved_value = "数据待获取（冲突未消解）"
        else:
            resolved_value = next(iter(normalized_values))
            status = "verified"
            if CHECK_STATUS_ORDER[actual_check_status] < CHECK_STATUS_ORDER[required_check_status]:
                status = "insufficient"
                notes.append(f"required {required_check_status}, got {actual_check_status}")
            if requires_primary_source and not has_primary_source:
                status = "insufficient"
                notes.append("missing primary source")

        usable_in_formal = (
            status == "verified"
            and not self._is_tertiary_only(source_tiers)
        )

        return FactRecord(
            claim_id=claim_id,
            metric_key=sample.metric_key,
            claim_group_id=sample.claim_group_id,
            gate_rule_id=f"gate:{sample.claim_group_id}",
            label=sample.label,
            claim=sample.claim,
            value=resolved_value,
            unit=sample.unit,
            fact_type=sample.fact_type,
            status=status,
            required_check_status=required_check_status,
            actual_check_status=actual_check_status,
            requires_primary_source=requires_primary_source,
            has_primary_source=has_primary_source,
            usable_in_formal=usable_in_formal,
            evidence_ids=[entry.evidence_id for entry in entries],
            evidence_count=len(unique_sources),
            source_tiers=source_tiers,
            notes=notes,
        )

    def _compile_active_template(
        self,
        symbol: str,
        stock_name: str,
        metadata: Optional[Dict[str, Any]],
    ) -> ActiveTemplate:
        metadata = metadata or {}
        asset_class, sector_override_id = self._classify_asset(symbol, stock_name, metadata)
        global_protocol = self.template_registry["global_protocol"]
        asset_class_base = self.template_registry["asset_class_bases"][asset_class]
        sector_override = self.template_registry["sector_overrides"].get(sector_override_id)
        if not sector_override or sector_override.get("asset_class") != asset_class:
            sector_override_id = self._resolve_sector_override_id(asset_class, sector_override_id)
            sector_override = self.template_registry["sector_overrides"][sector_override_id]

        required_claim_groups = _dedupe_preserve_order(
            asset_class_base.get("required_claim_groups", [])
            + sector_override.get("required_claim_groups", [])
        )
        quality_claim_groups = _dedupe_preserve_order(
            asset_class_base.get("quality_claim_groups", [])
            + sector_override.get("quality_claim_groups", [])
        )
        optional_claim_groups = _dedupe_preserve_order(
            asset_class_base.get("optional_claim_groups", [])
            + sector_override.get("optional_claim_groups", [])
        )
        blocked_if_missing = _dedupe_preserve_order(
            asset_class_base.get("blocked_if_missing", [])
            + sector_override.get("blocked_if_missing", [])
        )
        formal_only_sections = _dedupe_preserve_order(
            asset_class_base.get("formal_only_sections", [])
            + sector_override.get("formal_only_sections", [])
        )
        seat_weight_profile = sector_override.get("seat_weight_profile") or asset_class_base.get("seat_weight_profile")

        loaded_context_ids = [
            global_protocol["id"],
            asset_class_base["id"],
            sector_override_id,
        ]
        context_lines = []
        context_lines.extend(global_protocol.get("lines", []))
        context_lines.extend(asset_class_base.get("context_lines", []))
        context_lines.extend(sector_override.get("context_lines", []))
        context_text = "\n".join(
            [
                f"[global_protocol:{global_protocol['id']}]",
                *global_protocol.get("lines", []),
                f"[asset_class_base:{asset_class_base['id']}]",
                *asset_class_base.get("context_lines", []),
                f"[sector_override:{sector_override_id}]",
                *sector_override.get("context_lines", []),
            ]
        )

        return ActiveTemplate(
            template_id=f"{asset_class}:{sector_override_id}",
            asset_class=asset_class,
            display_name=sector_override.get("display_name", sector_override_id),
            global_protocol_id=global_protocol["id"],
            asset_class_base_id=asset_class_base["id"],
            sector_override_id=sector_override_id,
            required_claim_groups=required_claim_groups,
            quality_claim_groups=quality_claim_groups,
            optional_claim_groups=optional_claim_groups,
            blocked_if_missing=blocked_if_missing,
            formal_only_sections=formal_only_sections,
            seat_weight_profile=seat_weight_profile,
            loaded_context_ids=loaded_context_ids,
            context_text=context_text,
        )

    def _evaluate_template_packet(self, packet: FactPacket, active_template: ActiveTemplate) -> TemplateAssessment:
        verified_formal_groups = {
            fact.claim_group_id
            for fact in packet.verified_facts
            if fact.usable_in_formal
        }
        missing_required = [
            group_id for group_id in active_template.required_claim_groups
            if group_id not in verified_formal_groups
        ]
        missing_quality = [
            group_id for group_id in active_template.quality_claim_groups
            if group_id not in verified_formal_groups
        ]
        missing_blocked = [
            group_id for group_id in active_template.blocked_if_missing
            if group_id not in verified_formal_groups
        ]
        draft_reasons = [
            f"missing required claim group: {self._claim_group_label(group_id)}"
            for group_id in missing_required
        ]
        blocked_reasons = [
            f"blocked claim group missing: {self._claim_group_label(group_id)}"
            for group_id in missing_blocked
        ]
        return TemplateAssessment(
            formal_ready=not missing_required and not missing_blocked,
            missing_required_claim_groups=missing_required,
            missing_quality_claim_groups=missing_quality,
            missing_blocked_claim_groups=missing_blocked,
            usable_formal_claim_groups=sorted(verified_formal_groups),
            usable_quality_claim_groups=sorted(
                group_id for group_id in active_template.quality_claim_groups
                if group_id in verified_formal_groups
            ),
            draft_reasons=draft_reasons,
            blocked_reasons=blocked_reasons,
        )

    def compile_active_template(
        self,
        symbol: str,
        stock_name: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> ActiveTemplate:
        return self._compile_active_template(symbol, stock_name, metadata)

    def evaluate_template_packet(
        self,
        packet: FactPacket,
        active_template: ActiveTemplate,
    ) -> TemplateAssessment:
        return self._evaluate_template_packet(packet, active_template)

    def resolve_analysis_target(
        self,
        symbol: str,
        stock_name: Optional[str] = None,
    ) -> tuple[str, str]:
        resolved_stock_name = stock_name or symbol
        resolver = getattr(self.data_collector, "resolve_target", None)
        if not callable(resolver):
            return symbol, resolved_stock_name

        try:
            resolved = resolver(symbol=symbol, stock_name=stock_name or "")
        except TypeError:
            try:
                resolved = resolver(symbol, stock_name or "")
            except Exception:
                return symbol, resolved_stock_name
        except Exception:
            return symbol, resolved_stock_name

        resolved_symbol = symbol
        if isinstance(resolved, dict):
            resolved_symbol = _normalize_text_value(resolved.get("symbol")) or symbol
            resolved_stock_name = _normalize_text_value(resolved.get("stock_name")) or resolved_stock_name
        elif isinstance(resolved, (list, tuple)) and len(resolved) >= 2:
            resolved_symbol = _normalize_text_value(resolved[0]) or symbol
            resolved_stock_name = _normalize_text_value(resolved[1]) or resolved_stock_name

        return resolved_symbol, resolved_stock_name or resolved_symbol

    def build_seat_task(
        self,
        master_id: str,
        packet: FactPacket,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
        report_mode_hint: Optional[str] = None,
        attempt: int = 0,
        master_prompt: Optional[str] = None,
    ) -> Dict[str, Any]:
        mode = report_mode_hint or ("formal" if template_assessment.formal_ready else "draft")
        prompt_text = master_prompt or self._load_master_soul(master_id)
        return {
            "protocol_version": HARNESS_PROTOCOL_VERSION,
            "task_type": "seat_analysis",
            "symbol": packet.symbol,
            "stock_name": packet.stock_name,
            "master_id": master_id,
            "attempt": attempt,
            "report_mode_hint": mode,
            "master_prompt": prompt_text,
            "active_template": self._serialize_active_template(active_template, include_context_text=True),
            "template_assessment": self._serialize_template_assessment(template_assessment),
            "fact_packet": self._serialize_fact_packet_for_task(packet),
            "runner_policy": self._seat_runner_policy(),
            "runner_instructions": self._seat_runner_instructions(master_id=master_id, report_mode_hint=mode),
            "output_contract": self._seat_output_contract(mode),
        }

    def validate_seat_output(
        self,
        master_id: str,
        raw_output: Dict[str, Any] | MasterOpinion,
        packet: FactPacket,
        report_mode_hint: str,
    ) -> MasterOpinion:
        return self._coerce_master_output(master_id, raw_output, packet, report_mode_hint)

    def build_synthesis_task(
        self,
        packet: FactPacket,
        opinions: Sequence[MasterOpinion],
        active_template: ActiveTemplate,
    ) -> Dict[str, Any]:
        return {
            "protocol_version": HARNESS_PROTOCOL_VERSION,
            "task_type": "synthesis_status",
            "symbol": packet.symbol,
            "stock_name": packet.stock_name,
            "active_template": self._serialize_active_template(active_template, include_context_text=False),
            "fact_packet": {
                "packet_id": packet.packet_id,
                "generated_at": packet.generated_at,
                "verified_fact_count": len(packet.verified_facts),
                "unresolved_items": packet.unresolved_items[:8],
                "verification_summary": self._serialize_verification_summary(packet.verification_summary),
            },
            "opinions": [self._serialize_opinion_for_task(opinion) for opinion in opinions],
        }

    def report_to_dict(self, report: AnalysisReport) -> Dict[str, Any]:
        payload = self._report_to_dict(report)
        payload["report_url"] = report.report_url or ""
        return payload

    def _serialize_active_template(
        self,
        active_template: ActiveTemplate,
        include_context_text: bool,
    ) -> Dict[str, Any]:
        payload = {
            "template_id": active_template.template_id,
            "display_name": active_template.display_name,
            "asset_class": active_template.asset_class,
            "global_protocol_id": active_template.global_protocol_id,
            "asset_class_base_id": active_template.asset_class_base_id,
            "sector_override_id": active_template.sector_override_id,
            "required_claim_groups": active_template.required_claim_groups,
            "quality_claim_groups": active_template.quality_claim_groups,
            "optional_claim_groups": active_template.optional_claim_groups,
            "blocked_if_missing": active_template.blocked_if_missing,
            "formal_only_sections": active_template.formal_only_sections,
            "seat_weight_profile": active_template.seat_weight_profile,
            "loaded_context_ids": active_template.loaded_context_ids,
        }
        if include_context_text:
            payload["context_text"] = active_template.context_text
        return payload

    def _serialize_template_assessment(
        self,
        template_assessment: TemplateAssessment,
    ) -> Dict[str, Any]:
        return {
            "formal_ready": template_assessment.formal_ready,
            "missing_required_claim_groups": template_assessment.missing_required_claim_groups,
            "missing_quality_claim_groups": template_assessment.missing_quality_claim_groups,
            "missing_blocked_claim_groups": template_assessment.missing_blocked_claim_groups,
            "usable_formal_claim_groups": template_assessment.usable_formal_claim_groups,
            "usable_quality_claim_groups": template_assessment.usable_quality_claim_groups,
            "draft_reasons": template_assessment.draft_reasons,
            "blocked_reasons": template_assessment.blocked_reasons,
        }

    def _serialize_verification_summary(
        self,
        summary: VerificationSummary,
    ) -> Dict[str, Any]:
        return {
            "total_facts": summary.total_facts,
            "verified_facts": summary.verified_facts,
            "insufficient_facts": summary.insufficient_facts,
            "conflicted_facts": summary.conflicted_facts,
            "critical_failures": summary.critical_failures,
            "invalid_evidence_reasons": summary.invalid_evidence_reasons,
            "conflicted_claim_ids": summary.conflicted_claim_ids,
            "insufficient_claim_ids": summary.insufficient_claim_ids,
            "publishable": summary.publishable,
        }

    def _serialize_fact_packet_for_task(self, packet: FactPacket) -> Dict[str, Any]:
        return {
            "packet_id": packet.packet_id,
            "generated_at": packet.generated_at,
            "frozen": packet.frozen,
            "asset_class": packet.asset_class,
            "sector_id": packet.sector_id,
            "active_template_id": packet.active_template_id,
            "active_context_ids": packet.active_context_ids,
            "unresolved_items": packet.unresolved_items[:8],
            "verification_summary": self._serialize_verification_summary(packet.verification_summary),
            "verified_facts": [
                self._serialize_fact_for_task(packet, fact)
                for fact in packet.verified_facts
            ],
        }

    def _serialize_fact_for_task(
        self,
        packet: FactPacket,
        fact: FactRecord,
    ) -> Dict[str, Any]:
        evidence_rows = []
        for entry in packet.evidence_by_claim_id.get(fact.claim_id, [])[:2]:
            evidence_rows.append(
                {
                    "evidence_id": entry.evidence_id,
                    "source_name": entry.source_name,
                    "source_url": entry.source_url,
                    "retrieved_at": entry.retrieved_at,
                    "source_tier": entry.source_tier,
                    "confidence": entry.confidence,
                    "is_primary_source": entry.is_primary_source,
                }
            )
        return {
            "claim_id": fact.claim_id,
            "metric_key": fact.metric_key,
            "claim_group_id": fact.claim_group_id,
            "label": fact.label,
            "claim": fact.claim,
            "value": fact.value,
            "unit": fact.unit,
            "fact_type": fact.fact_type,
            "status": fact.status,
            "required_check_status": fact.required_check_status,
            "actual_check_status": fact.actual_check_status,
            "requires_primary_source": fact.requires_primary_source,
            "has_primary_source": fact.has_primary_source,
            "usable_in_formal": fact.usable_in_formal,
            "source_tiers": fact.source_tiers,
            "notes": fact.notes,
            "evidence": evidence_rows,
        }

    def _seat_output_contract(self, report_mode_hint: str) -> Dict[str, Any]:
        length_range = {"min_chars": 250, "max_chars": 400}
        if report_mode_hint == "draft":
            length_range = {"min_chars": 120, "max_chars": 220}
        return {
            "required_fields": [
                "score",
                "confidence",
                "seat_verdict",
                "persona_line",
                "verified_claim_ids",
                "evidence_backed_thesis",
                "counter_case",
                "missing_data_impact",
                "watch_items",
                "draft_mode_behavior",
                "seat_narrative",
            ],
            "seat_json_fields": [
                "seat_verdict",
                "persona_line",
                "verified_claim_ids",
                "evidence_backed_thesis",
                "counter_case",
                "missing_data_impact",
                "watch_items",
                "draft_mode_behavior",
            ],
            "seat_narrative": {
                **length_range,
                "rules": [
                    "Only cite verified claim_ids from the frozen fact packet.",
                    "Do not introduce new numbers in narrative expansion.",
                    "Keep personality and evidence separate.",
                ],
            },
        }

    def _seat_runner_policy(self) -> Dict[str, Any]:
        return {
            "input_mode": "seat_task_only",
            "data_access": "frozen_fact_packet_only",
            "network_access": "forbidden",
            "browser_tools": "forbidden",
            "search_tools": "forbidden",
            "external_fetch": "forbidden",
            "new_numeric_claims": "forbidden",
            "host_recommendations": {
                "prefer_seat_task_only": True,
                "disable_all_tools": True,
                "disable_network_tools": True,
                "disable_browser_tools": True,
                "disable_search_tools": True,
                "omit_legacy_kwargs_from_prompt": True,
            },
            "required_actions": [
                "Read only the structured seat_task payload.",
                "Use only verified facts already frozen into seat_task.fact_packet.",
                "Return a complete seat result even when data is thin.",
                "Express missing information through missing_data_impact and draft_mode_behavior.",
            ],
            "forbidden_actions": [
                "web_search",
                "web_fetch",
                "browser_open",
                "http_request",
                "fetch_url",
                "search_for_more_facts",
                "request_additional_market_data",
                "introduce_new_numbers",
            ],
        }

    def _seat_runner_instructions(
        self,
        master_id: str,
        report_mode_hint: str,
    ) -> Dict[str, str]:
        mode_line = (
            "Stay in draft behavior when evidence gaps remain."
            if report_mode_hint == "draft"
            else "Stay formal-safe and remain inside the verified claim set."
        )
        system_prompt = (
            f"You are the {master_id} seat inside Stock Analysis Council. "
            "You analyze only the frozen fact packet supplied in seat_task. "
            "You complete the task without any external browsing, searching, fetching, or tool use. "
            "You cite only verified claim_ids already present in seat_task.fact_packet. "
            "You keep every numeric statement anchored to supplied facts."
        )
        user_prompt = (
            "Read seat_task and return the required JSON result. "
            "Use the master prompt, active template, template assessment, and verified facts already included. "
            f"{mode_line} "
            "When evidence is thin, complete the response with missing_data_impact, counter_case, and watch_items. "
            "Return the seat output directly without requesting more data."
        )
        return {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
        }

    def _serialize_opinion_for_task(self, opinion: MasterOpinion) -> Dict[str, Any]:
        return {
            "master_id": opinion.master_id,
            "master_name": opinion.master_name,
            "rating": opinion.rating,
            "confidence": opinion.confidence,
            "verification_status": opinion.verification_status,
            "seat_verdict": opinion.seat_verdict,
            "persona_line": opinion.persona_line,
            "verified_claim_ids": opinion.verified_claim_ids,
            "evidence_backed_thesis": opinion.evidence_backed_thesis,
            "counter_case": opinion.counter_case,
            "missing_data_impact": opinion.missing_data_impact,
            "watch_items": opinion.watch_items,
            "draft_mode_behavior": opinion.draft_mode_behavior,
            "seat_narrative": opinion.seat_narrative,
        }

    async def _gather_master_opinions(
        self,
        packet: FactPacket,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
    ) -> tuple[List[MasterOpinion], List[AgentRunState]]:
        master_ids = self._get_masters_list()
        if not packet.verified_facts:
            await self._emit_progress(
                "council_skipped",
                f"{packet.symbol} skipped council fanout because no verified facts are available",
                symbol=packet.symbol,
            )
            skipped_states = [
                AgentRunState(
                    master_id=master_id,
                    run_id=f"{packet.symbol}-{master_id}-{uuid.uuid4().hex[:8]}",
                    session_key=f"native:{master_id}",
                    status="failed",
                    deadline_at=self._deadline_at(
                        self._compute_timeout_window(
                            timeout_stage="agent",
                            base_timeout_seconds=self.agent_timeout_seconds,
                        )
                    ),
                    error_message="no verified facts available for grounded analysis",
                )
                for master_id in master_ids
            ]
            return [], skipped_states

        semaphore = asyncio.Semaphore(self.max_concurrent_agents)
        states: Dict[str, AgentRunState] = {}
        opinions: Dict[str, MasterOpinion] = {}
        report_mode_hint = "formal" if template_assessment.formal_ready else "draft"
        total = len(master_ids)

        async def emit_council_snapshot(stage: str, message: str, **extra: Any) -> None:
            counts = self._summarize_agent_states(states, total)
            await self._emit_progress(
                stage,
                message,
                symbol=packet.symbol,
                total_seats=total,
                completed_seats=counts["completed"],
                running_seats=counts["running"],
                failed_seats=counts["failed"],
                pending_seats=counts["pending"],
                **extra,
            )

        async def run_master(master_id: str) -> None:
            state = AgentRunState(
                master_id=master_id,
                run_id=f"{packet.symbol}-{master_id}-{uuid.uuid4().hex[:8]}",
                session_key=f"native:{master_id}",
                deadline_at=self._deadline_at(
                    self._compute_timeout_window(
                        timeout_stage="agent",
                        base_timeout_seconds=self.agent_timeout_seconds,
                        packet=packet,
                        active_template=active_template,
                        attempt=0,
                    )
                ),
            )
            states[master_id] = state

            async with semaphore:
                for attempt in range(self.max_agent_retries + 1):
                    raw_output: Dict[str, Any] | None = None
                    state.status = "running"
                    state.retry_count = attempt
                    await emit_council_snapshot(
                        "seat_started",
                        f"{packet.symbol} seat {master_id} started",
                        master_id=master_id,
                        attempt=attempt + 1,
                        max_attempts=self.max_agent_retries + 1,
                    )
                    try:
                        raw_output = await self._run_single_master(
                            master_id=master_id,
                            packet=packet,
                            active_template=active_template,
                            template_assessment=template_assessment,
                            report_mode_hint=report_mode_hint,
                            attempt=attempt,
                        )
                        opinion = self._coerce_master_output(master_id, raw_output, packet, report_mode_hint)
                        state.status = "completed"
                        state.raw_output = opinion.raw_output
                        state.error_message = ""
                        opinions[master_id] = opinion
                        await emit_council_snapshot(
                            "seat_completed",
                            f"{packet.symbol} seat {master_id} completed",
                            master_id=master_id,
                            attempt=attempt + 1,
                        )
                        return
                    except Exception as exc:
                        state.error_message = str(exc)
                        state.raw_output = raw_output if isinstance(raw_output, dict) else None
                        if attempt < self.max_agent_retries:
                            await emit_council_snapshot(
                                "seat_retry",
                                f"{packet.symbol} seat {master_id} failed, retrying",
                                master_id=master_id,
                                attempt=attempt + 1,
                                error=str(exc),
                            )
                state.status = "failed"
                await emit_council_snapshot(
                    "seat_failed",
                    f"{packet.symbol} seat {master_id} failed",
                    master_id=master_id,
                    attempt=state.retry_count + 1,
                    error=state.error_message,
                )

        heartbeat_task: Optional[asyncio.Task[None]] = None
        heartbeat_interval = self._normalize_timeout(self.heartbeat_interval_seconds)
        stop_heartbeat = asyncio.Event()
        if heartbeat_interval:
            async def heartbeat() -> None:
                while not stop_heartbeat.is_set():
                    try:
                        await asyncio.wait_for(stop_heartbeat.wait(), timeout=heartbeat_interval)
                        return
                    except asyncio.TimeoutError:
                        counts = self._summarize_agent_states(states, total)
                        if counts["completed"] == total:
                            return
                        await self._emit_progress(
                            "council_heartbeat",
                            (
                                f"{packet.symbol} council heartbeat: "
                                f"{counts['completed']}/{total} completed, "
                                f"{counts['running']} running, {counts['failed']} failed"
                            ),
                            symbol=packet.symbol,
                            total_seats=total,
                            completed_seats=counts["completed"],
                            running_seats=counts["running"],
                            failed_seats=counts["failed"],
                            pending_seats=counts["pending"],
                        )

            heartbeat_task = asyncio.create_task(heartbeat())

        try:
            await asyncio.gather(*(run_master(master_id) for master_id in master_ids))
        finally:
            stop_heartbeat.set()
            if heartbeat_task:
                await heartbeat_task

        final_counts = self._summarize_agent_states(states, total)
        await self._emit_progress(
            "council_completed",
            f"{packet.symbol} council finished with {final_counts['completed']}/{total} completed seats",
            symbol=packet.symbol,
            total_seats=total,
            completed_seats=final_counts["completed"],
            failed_seats=final_counts["failed"],
        )
        ordered_opinions = [opinions[master_id] for master_id in master_ids if master_id in opinions]
        ordered_states = [states[master_id] for master_id in master_ids]
        return ordered_opinions, ordered_states

    async def _run_single_master(
        self,
        master_id: str,
        packet: FactPacket,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
        report_mode_hint: str,
        attempt: int,
    ) -> Dict[str, Any]:
        soul = self._load_master_soul(master_id)
        seat_task = self.build_seat_task(
            master_id=master_id,
            packet=packet,
            active_template=active_template,
            template_assessment=template_assessment,
            report_mode_hint=report_mode_hint,
            attempt=attempt,
            master_prompt=soul,
        )
        if self.subagent_runner:
            return await self._call_with_timeout(
                self.subagent_runner,
                timeout_seconds=self.agent_timeout_seconds,
                timeout_label=f"{master_id} seat runner",
                timeout_stage="agent",
                context_packet=packet,
                context_active_template=active_template,
                context_attempt=attempt,
                master_id=master_id,
                fact_packet=packet,
                active_template=active_template,
                active_template_context=active_template.context_text,
                template_assessment=template_assessment,
                report_mode_hint=report_mode_hint,
                attempt=attempt,
                master_prompt=soul,
                seat_task=seat_task,
            )
        return self._run_native_subagent(master_id, packet, active_template, template_assessment, report_mode_hint)

    def _run_native_subagent(
        self,
        master_id: str,
        packet: FactPacket,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
        report_mode_hint: str,
    ) -> Dict[str, Any]:
        selected_facts = self._select_facts_for_master(master_id, packet, active_template)
        if not selected_facts:
            raise ValueError(f"{master_id}: no verified facts available for grounded analysis")

        verified_claim_ids = [fact.claim_id for fact in selected_facts[:4]]
        thesis_fact_limit = 3 if report_mode_hint == "formal" else 2
        evidence_backed_thesis = [
            f"{fact.label}{fact.value}{fact.unit}，{fact.actual_check_status}。"
            for fact in selected_facts[:thesis_fact_limit]
        ]
        counter_case = []
        if template_assessment.missing_required_claim_groups:
            counter_case.append(
                "最低模板数据包未齐，当前只能做保守推断，不能把局部事实外推成完整结论。"
            )
        if packet.verification_summary.conflicted_claim_ids:
            counter_case.append("部分事实仍有冲突未消解，需要继续验证。")
        if not counter_case:
            counter_case.append("当前没有触发新的结构性反证，但仍需持续跟踪已验证 claim。")

        missing_data_impact = self._build_missing_data_impact(active_template, template_assessment, report_mode_hint)
        watch_items = [
            f"继续跟踪{self._claim_group_label(fact.claim_group_id)}"
            for fact in selected_facts[:2]
        ]
        watch_items.extend(
            f"补齐{self._claim_group_label(group_id)}"
            for group_id in template_assessment.missing_required_claim_groups[:2]
        )
        watch_items = _dedupe_preserve_order(watch_items)[:4]
        draft_mode_behavior = (
            "当前应以 draft 形式输出，强调事实、缺口与后续验证路径，不给正式投资结论。"
            if report_mode_hint == "draft"
            else "当前可进入 formal 候选状态，但仍需遵守事实优先和 claim 引用规则。"
        )
        score = self._score_master_view(master_id, selected_facts, packet, active_template)
        verification_status = self._derive_minimum_check_status(
            [fact.actual_check_status for fact in selected_facts]
        )
        confidence = self._derive_seat_confidence(
            verification_status=verification_status,
            report_mode_hint=report_mode_hint,
            template_assessment=template_assessment,
            packet=packet,
        )
        persona_line = self._build_persona_line(master_id)
        seat_verdict = self._build_seat_verdict(master_id, report_mode_hint, template_assessment, score)
        seat_narrative = self._build_seat_narrative(
            master_id=master_id,
            active_template=active_template,
            report_mode_hint=report_mode_hint,
            persona_line=persona_line,
            seat_verdict=seat_verdict,
            evidence_backed_thesis=evidence_backed_thesis,
            counter_case=counter_case,
            missing_data_impact=missing_data_impact,
            watch_items=watch_items,
        )

        return {
            "score": score,
            "confidence": confidence,
            "seat_verdict": seat_verdict,
            "persona_line": persona_line,
            "verified_claim_ids": verified_claim_ids,
            "evidence_backed_thesis": evidence_backed_thesis,
            "counter_case": counter_case,
            "missing_data_impact": missing_data_impact,
            "watch_items": watch_items,
            "draft_mode_behavior": draft_mode_behavior,
            "seat_narrative": seat_narrative,
            "quote": f"{master_id} 只基于已冻结事实包做风格化表达。",
            "seat_json": {
                "seat_verdict": seat_verdict,
                "persona_line": persona_line,
                "verified_claim_ids": verified_claim_ids,
                "evidence_backed_thesis": evidence_backed_thesis,
                "counter_case": counter_case,
                "missing_data_impact": missing_data_impact,
                "watch_items": watch_items,
                "draft_mode_behavior": draft_mode_behavior,
            },
        }

    def _coerce_master_output(
        self,
        master_id: str,
        raw_output: Dict[str, Any] | MasterOpinion,
        packet: FactPacket,
        report_mode_hint: str,
    ) -> MasterOpinion:
        if isinstance(raw_output, MasterOpinion):
            candidate = asdict(raw_output)
        elif isinstance(raw_output, dict):
            candidate = dict(raw_output)
        else:
            raise ValueError(f"{master_id}: subagent output must be dict or MasterOpinion")

        candidate = self._normalize_master_candidate(master_id, candidate, packet, report_mode_hint)

        required_fields = {
            "score",
            "confidence",
            "seat_verdict",
            "persona_line",
            "verified_claim_ids",
            "evidence_backed_thesis",
            "counter_case",
            "missing_data_impact",
            "watch_items",
            "draft_mode_behavior",
            "seat_narrative",
        }
        missing_fields = sorted(required_fields - set(candidate))
        if missing_fields:
            raise ValueError(f"{master_id}: missing required fields {missing_fields}")

        verified_claim_ids = candidate.get("verified_claim_ids")
        if not isinstance(verified_claim_ids, list) or not verified_claim_ids:
            raise ValueError(f"{master_id}: verified_claim_ids must be a non-empty list")

        facts_by_claim_id = packet.facts_by_claim_id
        referenced_facts: List[FactRecord] = []
        for claim_id in verified_claim_ids:
            fact = facts_by_claim_id.get(claim_id)
            if not fact:
                raise ValueError(f"{master_id}: unknown claim_id {claim_id}")
            if fact.status != "verified":
                raise ValueError(f"{master_id}: claim_id {claim_id} is not verified")
            referenced_facts.append(fact)

        for list_field in ("evidence_backed_thesis", "counter_case", "watch_items"):
            if not isinstance(candidate.get(list_field), list):
                raise ValueError(f"{master_id}: {list_field} must be a list")

        score = int(candidate["score"])
        if score < 0 or score > 100:
            raise ValueError(f"{master_id}: score out of range {score}")

        seat_narrative = _normalize_text_value(candidate["seat_narrative"])
        minimum_length = 250 if report_mode_hint == "formal" else 120
        maximum_length = 400 if report_mode_hint == "formal" else 220
        if len(seat_narrative) < minimum_length or len(seat_narrative) > maximum_length:
            raise ValueError(
                f"{master_id}: seat_narrative length must be within "
                f"{minimum_length}-{maximum_length} chars for {report_mode_hint} mode"
            )
        self._validate_narrative_numbers(master_id, seat_narrative, referenced_facts)

        evidence_bundle = [
            {
                "claim_id": fact.claim_id,
                "claim_group_id": fact.claim_group_id,
                "claim": fact.claim,
                "value": fact.value,
                "unit": fact.unit,
                "source_name": entry.source_name,
                "source_url": entry.source_url,
                "retrieved_at": entry.retrieved_at,
                "confidence": entry.confidence,
                "check_status": fact.actual_check_status,
            }
            for fact in referenced_facts
            for entry in packet.evidence_by_claim_id.get(fact.claim_id, [])[:2]
        ]
        verification_status = self._derive_minimum_check_status(
            [fact.actual_check_status for fact in referenced_facts]
        )
        description = self.master_configs.get("descriptions", {}).get(master_id, {})
        master_name = description.get("name", master_id.title())
        philosophy = description.get("philosophy", master_id)

        return MasterOpinion(
            master_id=master_id,
            master_name=master_name,
            philosophy=philosophy,
            rating=score,
            confidence=_normalize_text_value(candidate["confidence"]).lower(),
            seat_verdict=_normalize_text_value(candidate["seat_verdict"]),
            persona_line=_normalize_text_value(candidate["persona_line"]),
            verified_claim_ids=[_normalize_text_value(item) for item in verified_claim_ids],
            evidence_backed_thesis=[
                _normalize_text_value(item)
                for item in candidate.get("evidence_backed_thesis", [])
                if _normalize_text_value(item)
            ],
            counter_case=[
                _normalize_text_value(item)
                for item in candidate.get("counter_case", [])
                if _normalize_text_value(item)
            ],
            missing_data_impact=_normalize_text_value(candidate["missing_data_impact"]),
            watch_items=[
                _normalize_text_value(item)
                for item in candidate.get("watch_items", [])
                if _normalize_text_value(item)
            ],
            draft_mode_behavior=_normalize_text_value(candidate["draft_mode_behavior"]),
            seat_narrative=seat_narrative,
            verification_status=verification_status,
            quote=_normalize_text_value(candidate.get("quote")),
            evidence_bundle=evidence_bundle,
            key_points=[
                _normalize_text_value(candidate["persona_line"]),
                *[
                    _normalize_text_value(item)
                    for item in candidate.get("evidence_backed_thesis", [])
                    if _normalize_text_value(item)
                ],
            ],
            concerns=[
                _normalize_text_value(item)
                for item in candidate.get("counter_case", [])
                if _normalize_text_value(item)
            ],
            schema_valid=True,
            raw_output=candidate,
        )

    async def _conduct_debates(self, opinions: List[MasterOpinion]) -> List[DebateRound]:
        if len(opinions) < 2:
            return []
        debates: List[DebateRound] = []
        sorted_opinions = sorted(opinions, key=lambda opinion: opinion.rating, reverse=True)
        pairs_seen = set()
        for high_index, bull in enumerate(sorted_opinions):
            for bear in sorted_opinions[high_index + 1:]:
                gap = bull.rating - bear.rating
                if gap < self.debate_threshold:
                    continue
                key = tuple(sorted((bull.master_id, bear.master_id)))
                if key in pairs_seen:
                    continue
                pairs_seen.add(key)
                debates.append(
                    DebateRound(
                        topic=self._determine_debate_topic(bull, bear),
                        bull_opinion=bull,
                        bear_opinion=bear,
                        bull_arguments=self._build_grounded_arguments(bull, "bull"),
                        bear_arguments=self._build_grounded_arguments(bear, "bear"),
                        bull_challenges=[bear.missing_data_impact],
                        bear_challenges=[bull.missing_data_impact],
                        resolution="disagreement_remains" if gap >= 30 else "partial_consensus",
                        key_insight=f"{bull.master_name}与{bear.master_name}基于相同 claim_id 产生了不同贴现。",
                    )
                )
                if len(debates) >= self.debate_rounds:
                    return debates
        return debates

    async def _build_report(
        self,
        packet: FactPacket,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
        opinions: List[MasterOpinion],
        agent_runs: List[AgentRunState],
        debates: List[DebateRound],
        collector_diagnostics: Optional[List[Dict[str, Any]]] = None,
        collector_diagnostics_summary: Optional[Dict[str, Any]] = None,
    ) -> AnalysisReport:
        blocked_reasons, missing_masters = self._evaluate_blocked_state(packet, active_template, opinions, agent_runs)
        blocked_reasons = _dedupe_preserve_order(template_assessment.blocked_reasons + blocked_reasons)
        conflicted_claims = packet.verification_summary.conflicted_claim_ids[:]
        unresolved_items = _dedupe_preserve_order(
            packet.unresolved_items
            + template_assessment.draft_reasons
            + blocked_reasons
            + [run.error_message for run in agent_runs if run.error_message]
        )

        if blocked_reasons:
            report_mode = "blocked"
            publishable = False
            release_gate_passed = False
            score_available = False
            overall_score = None
            rating = "阻断"
            emoji = "⛔"
            score_label = "评分"
            score_confidence = "low"
            score_explanation = "本轮进入 blocked，评分需等待阻断原因处理后生成。"
            suitable_for = []
            pipeline_status = "blocked"
        elif template_assessment.formal_ready and not conflicted_claims and not packet.verification_summary.invalid_evidence_reasons:
            report_mode = "formal"
            publishable = True
            release_gate_passed = True
            score_available = True
            overall_score, rating, emoji = self._calculate_rating(opinions, active_template)
            score_label = "正式评分"
            score_confidence = self._derive_report_score_confidence(
                report_mode,
                packet,
                template_assessment,
                missing_masters,
            )
            score_explanation = self._build_score_explanation(
                report_mode,
                overall_score,
                score_confidence,
                template_assessment,
                packet,
            )
            suitable_for = self._determine_suitability(opinions, overall_score, active_template)
            pipeline_status = "published"
        else:
            report_mode = "draft"
            publishable = False
            release_gate_passed = False
            score_available = True
            overall_score, _, _ = self._calculate_rating(opinions, active_template)
            rating = "草稿"
            emoji = "📝"
            score_label = "研究评分"
            score_confidence = self._derive_report_score_confidence(
                report_mode,
                packet,
                template_assessment,
                missing_masters,
            )
            score_explanation = self._build_score_explanation(
                report_mode,
                overall_score,
                score_confidence,
                template_assessment,
                packet,
            )
            suitable_for = self._determine_draft_suitability(active_template)
            pipeline_status = "draft_ready"

        synthesis_engine = await self._select_synthesis_engine(packet, opinions, active_template)

        return AnalysisReport(
            symbol=packet.symbol,
            stock_name=packet.stock_name,
            analysis_date=datetime.now().isoformat(),
            pipeline_status=pipeline_status,
            report_mode=report_mode,
            publishable=publishable,
            score_available=score_available,
            fact_packet_id=packet.packet_id,
            active_template_id=active_template.template_id,
            active_context_ids=packet.active_context_ids[:],
            asset_class=packet.asset_class,
            overall_score=overall_score,
            rating=rating,
            rating_emoji=emoji,
            master_opinions=opinions,
            debates=debates,
            consensus_factors=self._extract_consensus(opinions),
            disagreement_factors=self._extract_disagreements(debates),
            risk_warnings=self._compile_risks(opinions, packet, template_assessment, missing_masters),
            suitable_for=suitable_for,
            verified_facts=packet.verified_facts,
            verification_summary=packet.verification_summary,
            data_sources=self._collect_data_sources(packet),
            collector_diagnostics=collector_diagnostics or [],
            collector_diagnostics_summary=collector_diagnostics_summary or {},
            unresolved_items=unresolved_items,
            missing_masters=missing_masters,
            conflicted_claims=conflicted_claims,
            missing_critical_claim_groups=template_assessment.missing_required_claim_groups,
            quality_data_gaps=template_assessment.missing_quality_claim_groups,
            blocked_reasons=blocked_reasons,
            agent_runs=agent_runs,
            synthesis_engine=synthesis_engine,
            release_gate_passed=release_gate_passed,
            score_label=score_label,
            score_confidence=score_confidence,
            score_explanation=score_explanation,
        )

    def _evaluate_blocked_state(
        self,
        packet: FactPacket,
        active_template: ActiveTemplate,
        opinions: List[MasterOpinion],
        agent_runs: List[AgentRunState],
    ) -> tuple[List[str], List[str]]:
        blocked_reasons: List[str] = []
        missing_masters: List[str] = []
        if not packet.frozen:
            blocked_reasons.append("Fact packet is not frozen")
        if packet.verification_summary.invalid_evidence_reasons:
            blocked_reasons.extend(packet.verification_summary.invalid_evidence_reasons)
        blocked_reasons.extend(
            item for item in packet.unresolved_items
            if item.startswith("infrastructure failure:")
        )
        if not packet.verified_facts:
            blocked_reasons.append("No verified facts available for draft-safe output")
        opinion_map = {opinion.master_id: opinion for opinion in opinions}
        for master_id in self._get_masters_list():
            state = next((run for run in agent_runs if run.master_id == master_id), None)
            if state is None or state.status != "completed":
                missing_masters.append(master_id)
                blocked_reasons.append(f"{master_id}: seat execution failed")
                continue
            if master_id not in opinion_map:
                missing_masters.append(master_id)
                blocked_reasons.append(f"{master_id}: missing validated opinion")
        return _dedupe_preserve_order(blocked_reasons), _dedupe_preserve_order(missing_masters)

    async def _select_synthesis_engine(
        self,
        packet: FactPacket,
        opinions: List[MasterOpinion],
        active_template: ActiveTemplate,
    ) -> str:
        if not self.harness_synthesizer:
            return "native_fallback"
        synthesis_task = self.build_synthesis_task(packet, opinions, active_template)
        try:
            response = await self._call_with_timeout(
                self.harness_synthesizer,
                timeout_seconds=self.synthesis_timeout_seconds,
                timeout_label="harness synthesizer",
                timeout_stage="synthesis",
                context_packet=packet,
                context_active_template=active_template,
                context_opinions=opinions,
                fact_packet=packet,
                opinions=opinions,
                active_template=active_template,
                synthesis_task=synthesis_task,
            )
            if isinstance(response, dict) and response.get("engine"):
                return _normalize_text_value(response["engine"])
        except Exception:
            return "native_fallback"
        return "harness"

    async def _generate_report_document(self, report: AnalysisReport) -> str:
        from scripts.feishu_generator import FeishuDocGenerator

        generator = FeishuDocGenerator()
        report_dict = self.report_to_dict(report)
        doc_content = generator.generate_report(report_dict)

        if self.output_format == "feishu_doc" and self.feishu_publisher:
            try:
                publish_result = await self._call_with_timeout(
                    self.feishu_publisher,
                    timeout_seconds=self.publisher_timeout_seconds,
                    timeout_label="feishu publisher",
                    timeout_stage="publisher",
                    context_opinions=report.master_opinions,
                    title=f"{report.stock_name}({report.symbol}) - 投资分析报告",
                    markdown=doc_content,
                    report=report,
                )
                if isinstance(publish_result, dict) and publish_result.get("doc_url"):
                    return _normalize_text_value(publish_result["doc_url"])
            except Exception as exc:
                await self._emit_progress(
                    "publish_fallback",
                    f"{report.symbol} remote publish failed, keeping local markdown",
                    symbol=report.symbol,
                    error=str(exc),
                )

        Path(self.report_dir).mkdir(parents=True, exist_ok=True)
        file_path = Path(self.report_dir) / f"{report.symbol}_{report.report_mode}_report.md"
        file_path.write_text(doc_content, encoding="utf-8")
        return str(file_path)

    async def _generate_feishu_doc(self, report: AnalysisReport) -> str:
        return await self._generate_report_document(report)

    def _report_to_dict(self, report: AnalysisReport) -> Dict[str, Any]:
        summary = self._build_report_summary(report)
        blocked_diagnostics = self._build_blocked_diagnostics(report) if report.report_mode == "blocked" else {}
        draft_diagnostics = self._build_draft_diagnostics(report) if report.report_mode == "draft" else {}
        verified_facts = [
            {
                "claim_id": fact.claim_id,
                "claim_group_id": fact.claim_group_id,
                "label": fact.label,
                "value": fact.value,
                "unit": fact.unit,
                "fact_type": fact.fact_type,
                "verification_status": fact.actual_check_status,
                "required_status": fact.required_check_status,
            }
            for fact in report.verified_facts
        ]
        missing_critical_data = [
            {
                "claim_group_id": group_id,
                "label": self._claim_group_label(group_id),
            }
            for group_id in report.missing_critical_claim_groups
        ]
        quality_data_gaps = [
            {
                "claim_group_id": group_id,
                "label": self._claim_group_label(group_id),
            }
            for group_id in report.quality_data_gaps
        ]

        return {
            "symbol": report.symbol,
            "stock_name": report.stock_name,
            "analysis_date": report.analysis_date,
            "pipeline_status": report.pipeline_status,
            "report_mode": report.report_mode,
            "publishable": report.publishable,
            "score_available": report.score_available,
            "release_gate_passed": report.release_gate_passed,
            "fact_packet_id": report.fact_packet_id,
            "active_template_id": report.active_template_id,
            "asset_class": report.asset_class,
            "overall_score": report.overall_score,
            "rating": report.rating,
            "rating_emoji": report.rating_emoji,
            "score_label": report.score_label,
            "score_confidence": report.score_confidence,
            "score_explanation": report.score_explanation,
            "summary": summary["summary"],
            "verified_facts_summary": summary["verified_facts_summary"],
            "inference_summary": summary["inference_summary"],
            "verified_facts": verified_facts,
            "missing_critical_data": missing_critical_data,
            "quality_data_gaps": quality_data_gaps,
            "active_context_ids": report.active_context_ids,
            "master_opinions": [
                {
                    "master_id": opinion.master_id,
                    "master_name": opinion.master_name,
                    "rating": opinion.rating,
                    "confidence": opinion.confidence,
                    "score_summary": self._build_master_score_summary(opinion),
                    "verification_status": opinion.verification_status,
                    "seat_verdict": opinion.seat_verdict,
                    "persona_line": opinion.persona_line,
                    "verified_claim_ids": opinion.verified_claim_ids,
                    "evidence_backed_thesis": opinion.evidence_backed_thesis,
                    "counter_case": opinion.counter_case,
                    "missing_data_impact": opinion.missing_data_impact,
                    "watch_items": opinion.watch_items,
                    "draft_mode_behavior": opinion.draft_mode_behavior,
                    "seat_narrative": opinion.seat_narrative,
                    "seat_json": {
                        "seat_verdict": opinion.seat_verdict,
                        "persona_line": opinion.persona_line,
                        "verified_claim_ids": opinion.verified_claim_ids,
                        "evidence_backed_thesis": opinion.evidence_backed_thesis,
                        "counter_case": opinion.counter_case,
                        "missing_data_impact": opinion.missing_data_impact,
                        "watch_items": opinion.watch_items,
                        "draft_mode_behavior": opinion.draft_mode_behavior,
                    },
                    "quote": opinion.quote,
                    "evidence_bundle": opinion.evidence_bundle,
                    "key_claim_ids": opinion.verified_claim_ids,
                    "thesis": opinion.thesis,
                    "anti_thesis": opinion.anti_thesis,
                    "risks": opinion.risks,
                    "catalysts": opinion.catalysts,
                }
                for opinion in report.master_opinions
            ],
            "debates": [
                {
                    "topic": debate.topic,
                    "bull_master": debate.bull_opinion.master_name,
                    "bear_master": debate.bear_opinion.master_name,
                    "bull_arguments": debate.bull_arguments,
                    "bear_arguments": debate.bear_arguments,
                    "resolution": debate.resolution,
                    "key_insight": debate.key_insight,
                }
                for debate in report.debates
            ],
            "consensus_factors": report.consensus_factors,
            "disagreement_factors": report.disagreement_factors,
            "risk_warnings": report.risk_warnings,
            "suitable_for": report.suitable_for,
            "verification_summary": {
                "total_facts": report.verification_summary.total_facts,
                "verified_facts": report.verification_summary.verified_facts,
                "insufficient_facts": report.verification_summary.insufficient_facts,
                "conflicted_facts": report.verification_summary.conflicted_facts,
                "critical_failures": report.verification_summary.critical_failures,
                "invalid_evidence_reasons": report.verification_summary.invalid_evidence_reasons,
            },
            "data_sources": report.data_sources,
            "collector_diagnostics_summary": report.collector_diagnostics_summary,
            "collector_diagnostics": report.collector_diagnostics,
            "unresolved_items": report.unresolved_items,
            "missing_masters": report.missing_masters,
            "conflicted_claims": report.conflicted_claims,
            "blocked_reasons": report.blocked_reasons,
            "blocked_diagnostics": blocked_diagnostics,
            "draft_diagnostics": draft_diagnostics,
            "synthesis_engine": report.synthesis_engine,
            "agent_runs": [
                {
                    "master_id": run.master_id,
                    "status": run.status,
                    "retry_count": run.retry_count,
                    "error_message": run.error_message,
                    "deadline_at": run.deadline_at,
                }
                for run in report.agent_runs
            ],
        }

    def _build_report_summary(self, report: AnalysisReport) -> Dict[str, str]:
        if report.report_mode == "formal":
            return {
                "summary": f"{report.stock_name}已通过活动模板与12席委员会的正式门禁，可发布正式结论。",
                "verified_facts_summary": f"当前活动模板为 {report.active_template_id}，关键 claim group 已满足 formal 要求。",
                "inference_summary": "以下判断基于已验证事实与 12 席观点综合生成。",
            }
        if report.report_mode == "draft":
            draft_diagnostics = self._build_draft_diagnostics(report)
            missing_labels = "、".join(
                item.get("label", "")
                for item in draft_diagnostics.get("missing_critical_data", [])[:6]
                if item.get("label")
            )
            return {
                "summary": draft_diagnostics.get("summary", f"{report.stock_name}当前输出 draft。"),
                "verified_facts_summary": "已验证事实可用于形成研究草稿和研究评分，正式评级继续留在 formal 输出中。",
                "inference_summary": f"当前最关键缺口包括：{missing_labels or '待补充模板必需数据'}。",
            }
        blocked_diagnostics = self._build_blocked_diagnostics(report)
        next_steps_text = "；".join(blocked_diagnostics.get("next_steps", [])[:3]) or "先处理阻断原因，再重新运行。"
        return {
            "summary": blocked_diagnostics.get("summary") or f"{report.stock_name}当前被 blocked，暂不能稳定生成可用报告。",
            "verified_facts_summary": (
                f"阻断类型：{blocked_diagnostics.get('category_label', 'workflow_gate')}，"
                f"委员会状态：{blocked_diagnostics.get('council_status_label', 'unknown')}，"
                f"已验证事实：{blocked_diagnostics.get('verified_facts_count', 0)}。"
            ),
            "inference_summary": next_steps_text,
        }

    def _build_master_score_summary(self, opinion: MasterOpinion) -> str:
        thesis = opinion.evidence_backed_thesis[0] if opinion.evidence_backed_thesis else "已验证事实数量有限"
        if opinion.confidence == "high":
            confidence_reason = "引用事实校验层级较高"
        elif opinion.confidence == "low":
            confidence_reason = opinion.missing_data_impact or "关键数据仍需补齐"
        else:
            confidence_reason = opinion.missing_data_impact or "部分数据仍需继续复核"
        return f"评分依据：{thesis} 信心依据：{confidence_reason}"

    def _confidence_label(self, value: str) -> str:
        return {
            "high": "高",
            "medium": "中",
            "low": "低",
            "高": "高",
            "中": "中",
            "低": "低",
        }.get(value, value)

    def _build_draft_diagnostics(self, report: AnalysisReport) -> Dict[str, Any]:
        missing_critical_data = [
            {
                "claim_group_id": group_id,
                "label": self._claim_group_label(group_id),
                **self._required_verification_for_claim_group(group_id),
                "issue": "活动模板 formal 最低数据包缺少该 claim group。",
            }
            for group_id in report.missing_critical_claim_groups
        ]
        quality_data_gaps = [
            {
                "claim_group_id": group_id,
                "label": self._claim_group_label(group_id),
                **self._required_verification_for_claim_group(group_id),
                "issue": "行业质量数据缺失，影响置信度与席位分歧，不单独阻断 formal。",
            }
            for group_id in report.quality_data_gaps
        ]
        unstable_data_points: List[Dict[str, str]] = []
        for group in missing_critical_data:
            unstable_data_points.append(
                {
                    "claim_group_id": group["claim_group_id"],
                    "label": group["label"],
                    "required_check_status": group["required_check_status"],
                    "requires_primary_source": group["requires_primary_source"],
                    "issue": "缺少可用于 formal 的双源证据链或主源复核。",
                }
            )
        for claim_id in report.verification_summary.insufficient_claim_ids[:8]:
            unstable_data_points.append(
                {
                    "claim_id": claim_id,
                    "label": self._claim_group_label(claim_id),
                    "issue": "该 claim 未达到要求校验级别或主源要求。",
                }
            )
        for claim_id in report.conflicted_claims[:8]:
            unstable_data_points.append(
                {
                    "claim_id": claim_id,
                    "label": self._claim_group_label(claim_id),
                    "issue": "不同来源之间存在冲突，需统一口径。",
                }
            )
        if report.collector_diagnostics_summary.get("error_count"):
            unstable_data_points.append(
                {
                    "label": "collector",
                    "issue": (
                        "采集链路存在错误，error_count="
                        f"{report.collector_diagnostics_summary.get('error_count', 0)}。"
                    ),
                }
            )
        reasons = _dedupe_preserve_order(
            [
                "formal 门禁待补齐，当前评分按研究用途披露。",
                *report.unresolved_items,
            ]
        )
        if missing_critical_data:
            reasons.insert(0, "活动模板最低数据包未齐。")
        if report.conflicted_claims:
            reasons.insert(0, "事实包存在冲突 claim。")
        if report.verification_summary.invalid_evidence_reasons:
            reasons.insert(0, "事实包存在非法证据。")
        return {
            "score_suppressed": False,
            "score_disclosure": "research_score",
            "score_label": report.score_label,
            "score_confidence": report.score_confidence,
            "overall_score": report.overall_score,
            "score_explanation": report.score_explanation,
            "summary": (
                f"{report.stock_name}当前输出 draft，{report.score_label}"
                f"{report.overall_score}/100，信心值"
                f"{self._confidence_label(report.score_confidence)}；formal 门禁待补齐。"
            ),
            "reasons": _dedupe_preserve_order(reasons),
            "missing_critical_data": missing_critical_data,
            "quality_data_gaps": quality_data_gaps,
            "unstable_data_points": _dedupe_preserve_order_dicts(unstable_data_points),
        }

    def _build_blocked_diagnostics(self, report: AnalysisReport) -> Dict[str, Any]:
        invalid_evidence = report.verification_summary.invalid_evidence_reasons[:]
        infrastructure_failures = [
            item for item in report.unresolved_items
            if item.startswith("infrastructure failure:")
        ]
        seat_failures = [
            item for item in report.blocked_reasons
            if item.endswith(": seat execution failed") or item.endswith(": missing validated opinion")
        ]
        claim_failures: List[Dict[str, str]] = []
        seen_claim_failures: set[tuple[str, str]] = set()
        for item in report.unresolved_items:
            claim_failure = self._extract_claim_failure(item)
            if not claim_failure:
                continue
            dedupe_key = (claim_failure["claim_id"], claim_failure["issue"])
            if dedupe_key in seen_claim_failures:
                continue
            seen_claim_failures.add(dedupe_key)
            claim_failures.append(claim_failure)

        committee_size = len(self._get_masters_list())
        if report.missing_masters:
            if len(report.missing_masters) == committee_size and not report.master_opinions:
                council_status = "skipped"
            else:
                council_status = "partial_failure"
        else:
            council_status = "completed"

        if infrastructure_failures:
            category = "infrastructure"
            stage = "runtime"
            summary = f"{report.stock_name}本轮在基础设施链路收敛为 blocked，运行层已提前停止。"
        elif invalid_evidence:
            category = "evidence_validation"
            stage = "collect"
            summary = f"{report.stock_name}本轮在证据校验门禁收敛为 blocked，事实包里存在非法证据。"
        elif not report.verified_facts:
            category = "fact_verification"
            stage = "collect"
            summary = f"{report.stock_name}本轮在事实验证门禁收敛为 blocked，当前没有任何 verified facts，12 席 fanout 已跳过。"
        elif seat_failures or report.missing_masters:
            category = "seat_execution"
            stage = "council"
            summary = f"{report.stock_name}本轮在 12 席执行阶段收敛为 blocked，委员会输出未完整返回。"
        elif report.missing_critical_claim_groups:
            category = "template_gate"
            stage = "template"
            summary = f"{report.stock_name}本轮在模板门禁收敛为 blocked，关键 claim group 仍然缺失。"
        else:
            category = "workflow_gate"
            stage = "report"
            summary = f"{report.stock_name}本轮在工作流门禁收敛为 blocked，当前结果不足以生成稳定报告。"

        next_steps: List[str] = []
        if invalid_evidence:
            next_steps.append("清理非法 URL、空 URL 和缺失 `retrieved_at` 的证据条目。")
        for claim_failure in claim_failures[:4]:
            claim_id = claim_failure["claim_id"]
            next_steps.append(
                BLOCKED_NEXT_STEP_HINTS.get(
                    claim_id,
                    f"补齐 `{claim_id}` 的可验证证据链，形成一致口径。",
                )
            )
        if council_status == "skipped":
            next_steps.append("先把至少 1 个 claim 送进 `verified_facts`，再触发 12 席 fanout。")
        if seat_failures:
            next_steps.append("检查失败席位的 timeout、schema 和 runner 输出。")
        if infrastructure_failures:
            next_steps.append("检查 collector、subagent runner 或 synthesis harness 的超时与网络链路。")

        category_label_map = {
            "infrastructure": "基础设施阻断",
            "evidence_validation": "证据校验阻断",
            "fact_verification": "事实验证阻断",
            "seat_execution": "席位执行阻断",
            "template_gate": "模板门禁阻断",
            "workflow_gate": "流程门禁阻断",
        }
        council_status_label_map = {
            "completed": "已完成",
            "partial_failure": "部分失败",
            "skipped": "已跳过",
        }
        return {
            "category": category,
            "category_label": category_label_map.get(category, category),
            "stage": stage,
            "summary": summary,
            "verified_facts_count": len(report.verified_facts),
            "invalid_evidence_count": len(invalid_evidence),
            "conflicted_claim_count": len(report.conflicted_claims),
            "missing_masters_count": len(report.missing_masters),
            "council_status": council_status,
            "council_status_label": council_status_label_map.get(council_status, council_status),
            "top_blockers": report.unresolved_items[:5],
            "claim_failures": claim_failures[:5],
            "next_steps": _dedupe_preserve_order(next_steps),
        }

    def _extract_claim_failure(self, item: str) -> Optional[Dict[str, str]]:
        match = re.match(r"(?P<claim_id>[a-z0-9_]+):\s*(?P<issue>.+)", item)
        if not match:
            return None
        claim_id = match.group("claim_id")
        if claim_id.startswith("infrastructure"):
            return None
        return {
            "claim_id": claim_id,
            "issue": match.group("issue").strip(),
        }

    def _calculate_rating(self, opinions: List[MasterOpinion], active_template: ActiveTemplate) -> tuple[int, str, str]:
        profile = self.template_registry.get("seat_weight_profiles", {}).get(active_template.seat_weight_profile, {})
        total_score = 0.0
        total_weight = 0.0
        for opinion in opinions:
            weight = float(profile.get(opinion.master_id, 1.0))
            total_score += opinion.rating * weight
            total_weight += weight
        normalized_score = total_score / total_weight if total_weight else 0
        risk_points = int(self.weights.get("risk_adjustment", -0.05) * 100)
        final_score = max(0, min(100, int(round(normalized_score + risk_points))))

        if final_score >= 95:
            return final_score, "极力推荐", "⭐⭐⭐⭐⭐"
        if final_score >= 80:
            return final_score, "推荐", "🔶🔶🔶🔶"
        if final_score >= 60:
            return final_score, "中性", "➖➖➖"
        if final_score >= 40:
            return final_score, "不推荐", "▼▼▼"
        return final_score, "极力不推荐", "❌❌❌❌❌"

    def _extract_consensus(self, opinions: List[MasterOpinion]) -> List[str]:
        counter: Counter[str] = Counter()
        for opinion in opinions:
            counter.update(opinion.verified_claim_ids)
        return [claim_id for claim_id, count in counter.items() if count >= 3][:6]

    def _extract_disagreements(self, debates: List[DebateRound]) -> List[str]:
        return [debate.topic for debate in debates]

    def _compile_risks(
        self,
        opinions: List[MasterOpinion],
        packet: FactPacket,
        template_assessment: TemplateAssessment,
        missing_masters: List[str],
    ) -> List[str]:
        risks = []
        for opinion in opinions:
            risks.extend(opinion.counter_case)
        for claim_id in packet.verification_summary.conflicted_claim_ids:
            risks.append(f"{claim_id} 存在冲突未消解")
        for group_id in template_assessment.missing_required_claim_groups:
            risks.append(f"缺少关键数据：{self._claim_group_label(group_id)}")
        for group_id in template_assessment.missing_quality_claim_groups:
            risks.append(f"行业质量数据待补：{self._claim_group_label(group_id)}")
        if missing_masters:
            risks.append(f"委员会未齐：{', '.join(missing_masters)}")
        return _dedupe_preserve_order(risks)

    def _determine_suitability(
        self,
        opinions: List[MasterOpinion],
        score: int,
        active_template: ActiveTemplate,
    ) -> List[str]:
        suitable = [f"模板 {active_template.display_name} 下可承受中长期验证节奏的投资者"]
        if score >= 80:
            suitable.append("偏长期配置型投资者")
        elif score >= 60:
            suitable.append("证据导向型跟踪投资者")
        else:
            suitable.append("更适合继续观察的保守投资者")
        return _dedupe_preserve_order(suitable)

    def _determine_draft_suitability(self, active_template: ActiveTemplate) -> List[str]:
        return [f"当前仅适合研究型使用；模板 {active_template.display_name} 下暂不支持正式投资建议。"]

    def _derive_report_score_confidence(
        self,
        report_mode: str,
        packet: FactPacket,
        template_assessment: TemplateAssessment,
        missing_masters: Sequence[str],
    ) -> str:
        if report_mode == "formal":
            if template_assessment.missing_quality_claim_groups:
                return "medium"
            return "high"
        if report_mode == "draft":
            if (
                template_assessment.missing_required_claim_groups
                or packet.verification_summary.conflicted_claim_ids
                or packet.verification_summary.invalid_evidence_reasons
                or missing_masters
            ):
                return "low"
            if (
                template_assessment.missing_quality_claim_groups
                or packet.verification_summary.insufficient_claim_ids
            ):
                return "medium"
            return "high"
        return "low"

    def _build_score_explanation(
        self,
        report_mode: str,
        overall_score: Optional[int],
        score_confidence: str,
        template_assessment: TemplateAssessment,
        packet: FactPacket,
    ) -> str:
        score_text = f"{overall_score}/100" if overall_score is not None else "N/A"
        confidence_text = {"high": "高", "medium": "中", "low": "低"}.get(score_confidence, score_confidence)
        if report_mode == "formal":
            return f"正式评分为 {score_text}，信心值为{confidence_text}，依据是 formal 门禁、事实校验和 12 席输出均已满足发布条件。"
        if report_mode == "draft":
            gaps = [
                self._claim_group_label(group_id)
                for group_id in template_assessment.missing_required_claim_groups[:3]
            ]
            if packet.verification_summary.conflicted_claim_ids:
                gaps.append("冲突 claim 待消解")
            if packet.verification_summary.invalid_evidence_reasons:
                gaps.append("证据合规项待处理")
            gap_text = "、".join(gaps) or "质量数据待补"
            return f"研究评分为 {score_text}，信心值为{confidence_text}，依据是 12 席仅使用已验证事实评分，同时 formal 门禁还需补齐：{gap_text}。"
        return "本轮进入 blocked，评分需等待阻断原因处理后生成。"

    def _collect_data_sources(self, packet: FactPacket) -> List[Dict[str, Any]]:
        seen = set()
        sources = []
        for entry in packet.evidence_ledger:
            key = (entry.source_name, entry.source_url)
            if key in seen:
                continue
            seen.add(key)
            sources.append(
                {
                    "source_name": entry.source_name,
                    "source_url": entry.source_url,
                    "retrieved_at": entry.retrieved_at,
                    "source_tier": entry.source_tier,
                    "claim_group_id": entry.claim_group_id,
                }
            )
        return sources

    def _required_verification_for_fact_type(self, fact_type: str) -> tuple[str, bool]:
        if fact_type in TRIPLE_CHECK_FACT_TYPES:
            return "triple_checked", True
        if fact_type in DOUBLE_CHECK_FACT_TYPES:
            return "double_checked", fact_type in CORE_PRIMARY_FACT_TYPES
        return "double_checked", False

    def _required_verification_for_claim_group(self, claim_group_id: str) -> Dict[str, Any]:
        if (
            claim_group_id.startswith("valuation_")
            or claim_group_id in {"market_cap", "spot_price", "fund_size"}
        ):
            fact_type = "valuation_input" if claim_group_id.startswith("valuation_") else claim_group_id
            if claim_group_id == "spot_price":
                fact_type = "price"
            elif claim_group_id == "fund_size":
                fact_type = "market_cap"
            required_check_status, requires_primary_source = self._required_verification_for_fact_type(fact_type)
            return {
                "expected_fact_type": fact_type,
                "required_check_status": required_check_status,
                "requires_primary_source": requires_primary_source,
            }
        if (
            claim_group_id.startswith("income_")
            or claim_group_id.startswith("profitability_")
            or claim_group_id.startswith("cash_flow_")
            or claim_group_id.startswith("margin_")
            or claim_group_id.startswith("capital_")
            or claim_group_id.startswith("insurance_")
        ):
            required_check_status, requires_primary_source = self._required_verification_for_fact_type("core_financial")
            return {
                "expected_fact_type": "core_financial",
                "required_check_status": required_check_status,
                "requires_primary_source": requires_primary_source,
            }
        if claim_group_id in {"policy_signal", "regulation_update"}:
            required_check_status, requires_primary_source = self._required_verification_for_fact_type("policy")
            return {
                "expected_fact_type": "policy",
                "required_check_status": required_check_status,
                "requires_primary_source": requires_primary_source,
            }
        if claim_group_id == "technical_trend":
            required_check_status, requires_primary_source = self._required_verification_for_fact_type("technical_signal")
            return {
                "expected_fact_type": "technical_signal",
                "required_check_status": required_check_status,
                "requires_primary_source": requires_primary_source,
            }
        if claim_group_id == "sentiment_heat":
            required_check_status, requires_primary_source = self._required_verification_for_fact_type("sentiment")
            return {
                "expected_fact_type": "sentiment",
                "required_check_status": required_check_status,
                "requires_primary_source": requires_primary_source,
            }
        return {
            "expected_fact_type": "other",
            "required_check_status": "double_checked",
            "requires_primary_source": False,
        }

    def _calculate_check_status(self, source_count: int, has_primary_source: bool) -> str:
        if source_count >= 3 and has_primary_source:
            return "triple_checked"
        if source_count >= 2:
            return "double_checked"
        return "single_checked"

    def _derive_minimum_check_status(self, statuses: Sequence[str]) -> str:
        if not statuses:
            return "single_checked"
        minimum_value = min(CHECK_STATUS_ORDER.get(status, 0) for status in statuses)
        for status, value in CHECK_STATUS_ORDER.items():
            if value == minimum_value:
                return status
        return "single_checked"

    def _classify_asset(
        self,
        symbol: str,
        stock_name: str,
        metadata: Dict[str, Any],
    ) -> tuple[str, str]:
        asset_class = _normalize_text_value(metadata.get("asset_class"))
        sector_override_id = (
            _normalize_text_value(metadata.get("sector_override_id"))
            or _normalize_text_value(metadata.get("sector_id"))
        )
        if asset_class and sector_override_id:
            return asset_class, sector_override_id

        lowered_symbol = symbol.lower()
        lowered_name = f"{stock_name} {metadata.get('sector_name', '')} {metadata.get('industry', '')}".lower()
        if "etf" in lowered_name or "指数" in stock_name:
            return "index_etf", sector_override_id or "generic_index_etf"
        if any(token in lowered_name for token in ("期货", "主连", "commodity", "futures")):
            return "futures_commodity", sector_override_id or "generic_futures_commodity"

        if sector_override_id:
            return asset_class or "equity", sector_override_id

        for candidate_id, definition in self.template_registry["sector_overrides"].items():
            for keyword in definition.get("keywords", []):
                if keyword.lower() in lowered_name:
                    return definition["asset_class"], candidate_id

        return asset_class or "equity", "generic_equity"

    def _select_facts_for_master(
        self,
        master_id: str,
        packet: FactPacket,
        active_template: ActiveTemplate,
    ) -> List[FactRecord]:
        verified_facts = [fact for fact in packet.verified_facts if fact.usable_in_formal]
        if not verified_facts:
            verified_facts = packet.verified_facts
        if not verified_facts:
            return []
        preferred_groups = MASTER_FACT_PREFERENCES.get(master_id, [])
        selected: List[FactRecord] = []
        for group_id in preferred_groups:
            for fact in verified_facts:
                if fact.claim_group_id == group_id and fact not in selected:
                    selected.append(fact)
                    if len(selected) >= 4:
                        return selected
        template_groups = active_template.required_claim_groups + active_template.optional_claim_groups
        for group_id in template_groups:
            for fact in verified_facts:
                if fact.claim_group_id == group_id and fact not in selected:
                    selected.append(fact)
                    if len(selected) >= 4:
                        return selected
        for fact in verified_facts:
            if fact not in selected:
                selected.append(fact)
                if len(selected) >= 4:
                    break
        return selected

    def _score_master_view(
        self,
        master_id: str,
        selected_facts: Sequence[FactRecord],
        packet: FactPacket,
        active_template: ActiveTemplate,
    ) -> int:
        score = 70 + MASTER_SCORE_ADJUSTMENTS.get(master_id, 0)
        for fact in selected_facts:
            numeric_value = _parse_numeric(fact.value)
            if fact.claim_group_id in {"profitability_roe", "profitability_roa"} and numeric_value is not None:
                score += 4 if numeric_value > 0 else -5
                if fact.claim_group_id == "profitability_roe":
                    score += 3 if numeric_value >= 15 else -3
            elif fact.claim_group_id in {"valuation_pe", "valuation_pb"} and numeric_value is not None:
                score += 2 if numeric_value <= 25 else -2
            elif fact.claim_group_id in {"policy_signal", "regulation_update"}:
                lowered = fact.value.lower()
                if any(token in lowered for token in ("positive", "support", "tailwind", "利好")):
                    score += 2
                if any(token in lowered for token in ("negative", "headwind", "利空", "tighten")):
                    score -= 2
            elif fact.actual_check_status == "triple_checked":
                score += 1
        score -= len(packet.verification_summary.conflicted_claim_ids) * 3
        return max(0, min(100, score))

    def _derive_seat_confidence(
        self,
        verification_status: str,
        report_mode_hint: str,
        template_assessment: TemplateAssessment,
        packet: FactPacket,
    ) -> str:
        if (
            template_assessment.missing_required_claim_groups
            or packet.verification_summary.conflicted_claim_ids
            or packet.verification_summary.invalid_evidence_reasons
        ):
            return "low"
        if verification_status in {"double_checked", "triple_checked"} and report_mode_hint == "formal":
            return "high"
        if verification_status in {"double_checked", "triple_checked"}:
            return "medium"
        return "low"

    def _build_persona_line(self, master_id: str) -> str:
        description = self.master_configs.get("descriptions", {}).get(master_id, {})
        philosophy = description.get("philosophy", master_id)
        return f"{description.get('name', master_id.title())}视角：{philosophy}"

    def _build_seat_verdict(
        self,
        master_id: str,
        report_mode_hint: str,
        template_assessment: TemplateAssessment,
        score: int,
    ) -> str:
        if report_mode_hint == "draft":
            return "defer_formal_judgement"
        if score >= 75:
            return "constructive"
        if score >= 55:
            return "balanced"
        return "cautious"

    def _build_missing_data_impact(
        self,
        active_template: ActiveTemplate,
        template_assessment: TemplateAssessment,
        report_mode_hint: str,
    ) -> str:
        if report_mode_hint == "formal":
            return "活动模板最低数据包当前完整，可进行 formal 级别判断。"
        labels = "、".join(
            self._claim_group_label(group_id)
            for group_id in template_assessment.missing_required_claim_groups[:6]
        )
        return f"由于缺少 {labels or '关键模板数据'}，当前只能输出 draft 级研究结论。"

    def _build_seat_narrative(
        self,
        master_id: str,
        active_template: ActiveTemplate,
        report_mode_hint: str,
        persona_line: str,
        seat_verdict: str,
        evidence_backed_thesis: List[str],
        counter_case: List[str],
        missing_data_impact: str,
        watch_items: List[str],
    ) -> str:
        template_label = active_template.display_name
        persona_stub = persona_line.split("：", 1)[0]
        thesis_text = " ".join(evidence_backed_thesis)
        counter_text = " ".join(counter_case)
        watch_text = "；".join(watch_items[:3])
        if report_mode_hint == "formal":
            narrative = (
                f"{persona_stub}。在 {template_label} 模板下，我先确认所有论点都只建立在已验证 claim 之上。"
                f" 当前最能支撑判断的事实是：{thesis_text} 基于这组冻结证据，我把本席位结论放在 {seat_verdict}。"
                f" 但 formal 不等于无风险，因此必须把反向约束同时摆出来：{counter_text}"
                f" 这意味着当前可以进入正式候选，却不能跳过后续复核。"
                f" 我会继续跟踪 {watch_text}；只要这些观察项恶化，当前判断就要回退并重新验证。"
            )
            if len(narrative) > 400:
                narrative = (
                    f"{persona_stub}。在 {template_label} 模板下，我只接受已验证 claim。"
                    f" 当前事实显示：{' '.join(evidence_backed_thesis[:2])} 因而本席位暂列 {seat_verdict}。"
                    f" 同时必须保留反向约束：{' '.join(counter_case[:1])}"
                    f" 我会继续跟踪 {'；'.join(watch_items[:2])}，一旦恶化就回退并重验。"
                )
        else:
            narrative = (
                f"{persona_stub}。{template_label}关键数据未齐，只能保留 draft。"
                f" 已验证事实：{thesis_text} 主要约束：{counter_text}"
                f" {missing_data_impact} 缺口补齐前，我只跟踪 {watch_text}。"
            )
            if len(narrative) > 220:
                narrative = (
                    f"{persona_stub}。{template_label}关键数据未齐，只能 draft。"
                    f" 已验证事实：{' '.join(evidence_backed_thesis[:1])}"
                    f" 主要约束：{' '.join(counter_case[:1])} {missing_data_impact}"
                    f" 我只继续跟踪 {'；'.join(watch_items[:1])}。"
                )
        return narrative

    def _normalize_master_candidate(
        self,
        master_id: str,
        candidate: Dict[str, Any],
        packet: FactPacket,
        report_mode_hint: str,
    ) -> Dict[str, Any]:
        normalized = dict(candidate)
        seat_json = normalized.get("seat_json")
        if isinstance(seat_json, dict):
            merged = dict(seat_json)
            merged.update(normalized)
            normalized = merged

        required_fields = {
            "score",
            "confidence",
            "seat_verdict",
            "persona_line",
            "verified_claim_ids",
            "evidence_backed_thesis",
            "counter_case",
            "missing_data_impact",
            "watch_items",
            "draft_mode_behavior",
            "seat_narrative",
        }
        if required_fields.issubset(normalized):
            return normalized

        legacy_claim_ids = normalized.get("key_claim_ids") or normalized.get("verified_claim_ids")
        verified_claim_ids = (
            [_normalize_text_value(item) for item in legacy_claim_ids if _normalize_text_value(item)]
            if isinstance(legacy_claim_ids, list)
            else []
        )
        if not verified_claim_ids:
            verified_claim_ids = [fact.claim_id for fact in packet.verified_facts[:3]]

        evidence_backed_thesis = self._coerce_string_list(
            normalized.get("evidence_backed_thesis") or normalized.get("thesis")
        )
        if not evidence_backed_thesis and verified_claim_ids:
            evidence_backed_thesis = [
                f"{claim_id} 已在冻结事实包中完成验证。"
                for claim_id in verified_claim_ids[:2]
            ]

        counter_case = self._coerce_string_list(
            normalized.get("counter_case") or normalized.get("anti_thesis") or normalized.get("risks")
        )
        if not counter_case:
            counter_case = ["仍需警惕缺口、冲突或后续数据变化带来的结论回退。"]

        watch_items = self._coerce_string_list(
            normalized.get("watch_items") or normalized.get("catalysts") or normalized.get("invalidation_conditions")
        )
        if not watch_items:
            watch_items = [f"继续跟踪 {claim_id}" for claim_id in verified_claim_ids[:2]]

        persona_line = _normalize_text_value(normalized.get("persona_line")) or self._build_persona_line(master_id)
        seat_verdict = _normalize_text_value(normalized.get("seat_verdict")) or (
            "defer_formal_judgement" if report_mode_hint == "draft" else "balanced"
        )
        missing_data_impact = _normalize_text_value(normalized.get("missing_data_impact")) or (
            "当前仅能基于已验证事实做保守判断，新增关键数据前不应升级为正式结论。"
            if report_mode_hint == "draft"
            else "当前引用链完整，可进入 formal 候选状态。"
        )
        draft_mode_behavior = _normalize_text_value(normalized.get("draft_mode_behavior")) or (
            "当前应以 draft 形式输出，强调事实、缺口与后续验证路径，不给正式投资结论。"
            if report_mode_hint == "draft"
            else "当前可进入 formal 候选状态，但仍需遵守事实优先和 claim 引用规则。"
        )
        seat_narrative = _normalize_text_value(normalized.get("seat_narrative")) or self._build_legacy_seat_narrative(
            persona_line=persona_line,
            report_mode_hint=report_mode_hint,
            evidence_backed_thesis=evidence_backed_thesis,
            counter_case=counter_case,
            missing_data_impact=missing_data_impact,
            watch_items=watch_items,
        )

        normalized["score"] = normalized.get("score", 70)
        normalized["confidence"] = normalized.get("confidence", "medium")
        normalized["seat_verdict"] = seat_verdict
        normalized["persona_line"] = persona_line
        normalized["verified_claim_ids"] = verified_claim_ids
        normalized["evidence_backed_thesis"] = evidence_backed_thesis
        normalized["counter_case"] = counter_case
        normalized["missing_data_impact"] = missing_data_impact
        normalized["watch_items"] = watch_items
        normalized["draft_mode_behavior"] = draft_mode_behavior
        normalized["seat_narrative"] = seat_narrative
        return normalized

    def _coerce_string_list(self, value: Any) -> List[str]:
        if isinstance(value, list):
            return [_normalize_text_value(item) for item in value if _normalize_text_value(item)]
        text = _normalize_text_value(value)
        return [text] if text else []

    def _build_legacy_seat_narrative(
        self,
        persona_line: str,
        report_mode_hint: str,
        evidence_backed_thesis: List[str],
        counter_case: List[str],
        missing_data_impact: str,
        watch_items: List[str],
    ) -> str:
        persona_stub = persona_line.split("：", 1)[0]
        thesis_text = " ".join(evidence_backed_thesis)
        counter_text = " ".join(counter_case)
        watch_text = "；".join(watch_items[:3])
        if report_mode_hint == "formal":
            narrative = (
                f"{persona_stub}。我只接受冻结事实包里已经验证完成的 claim。"
                f" 当前证据显示：{thesis_text} 因此本席位可以给出 formal 候选意见。"
                f" 但需要同步保留反向约束：{counter_text}"
                f" 我会继续跟踪 {watch_text}，一旦关键观察项恶化，就应立即回退并重新核验。"
            )
            if len(narrative) > 400:
                narrative = (
                    f"{persona_stub}。我只接受已验证 claim。"
                    f" 当前证据：{' '.join(evidence_backed_thesis[:2])}"
                    f" 反向约束：{' '.join(counter_case[:1])}"
                    f" 后续继续跟踪 {'；'.join(watch_items[:2])}。"
                )
            return narrative
        narrative = (
            f"{persona_stub}。当前只能给出 draft 级研究意见。"
            f" 已验证事实显示：{thesis_text} 但仍需同时强调：{counter_text}"
            f" {missing_data_impact} 在缺口补齐前，我只跟踪 {watch_text}，不升级为正式投票。"
        )
        if len(narrative) > 220:
            narrative = (
                f"{persona_stub}。当前只能 draft。"
                f" 已验证事实：{' '.join(evidence_backed_thesis[:1])}"
                f" 约束：{' '.join(counter_case[:1])} {missing_data_impact}"
                f" 我只跟踪 {'；'.join(watch_items[:1])}。"
            )
        return narrative

    def _validate_narrative_numbers(
        self,
        master_id: str,
        seat_narrative: str,
        referenced_facts: Sequence[FactRecord],
    ) -> None:
        allowed_tokens = set()
        for fact in referenced_facts:
            allowed_tokens.update(_extract_numeric_tokens(f"{fact.value}{fact.unit}"))
            allowed_tokens.update(_extract_numeric_tokens(fact.claim))
        narrative_tokens = set(_extract_numeric_tokens(seat_narrative))
        unexpected_tokens = sorted(token for token in narrative_tokens if token not in allowed_tokens)
        if unexpected_tokens:
            raise ValueError(
                f"{master_id}: seat_narrative introduces unverified numeric tokens {unexpected_tokens}"
            )

    def _build_grounded_arguments(self, opinion: MasterOpinion, position: str) -> List[str]:
        if position == "bull":
            arguments = opinion.evidence_backed_thesis + opinion.watch_items[:2]
        else:
            arguments = opinion.counter_case + [opinion.missing_data_impact]
        return [argument for argument in arguments if argument][:3]

    def _determine_debate_topic(self, bull: MasterOpinion, bear: MasterOpinion) -> str:
        shared_claims = set(bull.verified_claim_ids) & set(bear.verified_claim_ids)
        if shared_claims:
            return "同一 verified claim 的不同贴现方式"
        return f"{bull.master_name} vs {bear.master_name} 解释分歧"

    def _infer_claim_group(
        self,
        metric_key: str,
        label: str,
        claim: str,
        fact_type: Any,
    ) -> str:
        haystack = f"{metric_key} {label} {claim} {_normalize_text_value(fact_type)}".lower()
        for claim_group_id, patterns in CLAIM_GROUP_PATTERNS:
            if any(pattern.lower() in haystack for pattern in patterns):
                return claim_group_id
        if _normalize_text_value(fact_type) == "price":
            return "price_close"
        if _normalize_text_value(fact_type) == "market_cap":
            return "market_cap"
        return "other"

    def _claim_group_label(self, claim_group_id: str) -> str:
        return self.template_registry.get("claim_group_labels", {}).get(claim_group_id, claim_group_id)

    def _is_valid_source_url(self, url: str) -> bool:
        if not url or not url.startswith(("http://", "https://")):
            return False
        lowered = url.lower()
        return not any(snippet in lowered for snippet in PLACEHOLDER_HOST_SNIPPETS)

    def _infer_source_tier(self, source_url: str) -> str:
        lowered = source_url.lower()
        if any(
            domain in lowered
            for domain in (
                "sse.com.cn",
                "szse.cn",
                "cninfo.com.cn",
                "hkex.com.hk",
                "hkexnews.hk",
                "sec.gov",
                "gov.cn",
                "miit.gov.cn",
            )
        ):
            return "primary"
        if any(domain in lowered for domain in ("eastmoney.com", "10jqka.com.cn", "reuters.com", "bloomberg.com", "finance.yahoo.com")):
            return "secondary"
        return "tertiary"

    def _is_tertiary_only(self, source_tiers: Sequence[str]) -> bool:
        return bool(source_tiers) and set(source_tiers) == {"tertiary"}

    def _load_master_soul(self, master_id: str) -> str:
        prompt_path = Path("assets/prompts") / f"{master_id}.md"
        contract_path = Path("assets/prompts") / "_seat_contract.md"
        prompt_parts = []
        if prompt_path.exists():
            prompt_parts.append(prompt_path.read_text(encoding="utf-8"))
        if contract_path.exists():
            prompt_parts.append(contract_path.read_text(encoding="utf-8"))
        if prompt_parts:
            return "\n\n".join(prompt_parts)
        return f"You are {master_id}, a legendary investor."

    def _resolve_sector_override_id(self, asset_class: str, requested_id: str) -> str:
        sector_overrides = self.template_registry["sector_overrides"]
        candidate = sector_overrides.get(requested_id)
        if candidate and candidate.get("asset_class") == asset_class:
            return requested_id
        generic_id = f"generic_{asset_class}"
        candidate = sector_overrides.get(generic_id)
        if candidate and candidate.get("asset_class") == asset_class:
            return generic_id
        for key, value in sector_overrides.items():
            if value.get("asset_class") == asset_class:
                return key
        if asset_class == "equity":
            return "generic_equity"
        raise KeyError(f"No sector override configured for asset class {asset_class}")

    def _get_masters_list(self) -> List[str]:
        if self.enforce_full_committee:
            return FULL_COMMITTEE_ORDER[:]
        if self.masters == "all":
            return FULL_COMMITTEE_ORDER[:]
        return [master_id for master_id in self.masters if master_id in FULL_COMMITTEE_ORDER]

    def _load_weights(self) -> Dict[str, float]:
        try:
            with open("config/weights.json", encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {
                "value_investors": 0.40,
                "growth_investors": 0.20,
                "macro_investors": 0.15,
                "market_sentiment": 0.15,
                "risk_adjustment": -0.05,
            }

    def _load_master_configs(self) -> Dict[str, Any]:
        try:
            with open("config/masters.json", encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {
                "core": ["buffett", "munger", "klarman", "duan"],
                "growth": ["fisher", "lynch"],
                "macro": ["marks", "bogle"],
                "market": ["retail", "institutional", "technical", "policy"],
                "descriptions": {},
            }

    def _load_template_registry(self) -> Dict[str, Any]:
        with open("config/templates.json", encoding="utf-8") as handle:
            return json.load(handle)

    def _resolve_default_data_collector(self) -> Optional[Callable[..., Awaitable[Any] | Any]]:
        timestamp = datetime.now().isoformat()
        try:
            collector = _build_default_data_collector(
                timeout_seconds=self.collector_timeout_seconds,
                logger=self.logger,
            )
        except Exception as exc:
            self.logger.info(
                json.dumps(
                    {
                        "stage": "collector_bootstrap_skipped",
                        "message": "default AkShare collector unavailable; falling back to injected or replay-only mode",
                        "timestamp": timestamp,
                        "error": str(exc),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            return None

        self.logger.info(
            json.dumps(
                {
                    "stage": "collector_bootstrap_enabled",
                    "message": "default AkShare collector enabled for stage-1 structured fetch",
                    "timestamp": timestamp,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return collector

    def _configure_logger(self) -> logging.Logger:
        log_dir = Path(self.log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        logger_name = f"stock_analysis_council.{self.log_file_path.resolve()}"
        logger = logging.getLogger(logger_name)
        logger.setLevel(getattr(logging, str(self.log_level).upper(), logging.INFO))
        logger.propagate = False

        has_handler = any(
            isinstance(handler, TimedRotatingFileHandler)
            and Path(getattr(handler, "baseFilename", "")).resolve() == self.log_file_path.resolve()
            for handler in logger.handlers
        )
        if not has_handler:
            handler = TimedRotatingFileHandler(
                filename=self.log_file_path,
                when="midnight",
                interval=1,
                backupCount=max(self.log_backup_days, self.log_compress_after_days + 2),
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)
        return logger

    def _maintain_log_files(self) -> None:
        log_dir = Path(self.log_dir)
        if not log_dir.exists():
            return

        now_ts = time.time()
        compress_before = (
            now_ts - (self.log_compress_after_days * 86400)
            if self.log_compress_after_days > 0
            else None
        )
        delete_before = (
            now_ts - (self.log_backup_days * 86400)
            if self.log_backup_days > 0
            else None
        )

        for path in sorted(log_dir.glob(f"{self.log_file_path.name}*")):
            if path == self.log_file_path:
                continue
            try:
                mtime = path.stat().st_mtime
            except FileNotFoundError:
                continue

            if delete_before is not None and mtime < delete_before:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                continue

            if path.suffix == ".gz":
                continue
            if compress_before is None or mtime >= compress_before:
                continue

            compressed_path = Path(f"{path}.gz")
            if compressed_path.exists():
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                continue

            try:
                with path.open("rb") as source, gzip.open(compressed_path, "wb") as target:
                    shutil.copyfileobj(source, target)
                path.unlink()
            except FileNotFoundError:
                continue

    def _normalize_timeout(self, value: Optional[float]) -> Optional[float]:
        if value is None:
            return None
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            return None
        return normalized if normalized > 0 else None

    def _deadline_at(self, timeout_seconds: Optional[float]) -> str:
        normalized = self._normalize_timeout(timeout_seconds)
        if normalized is None:
            return ""
        return (datetime.now() + timedelta(seconds=normalized)).isoformat()

    def _current_run_context(self) -> Optional[AnalysisRunContext]:
        return CURRENT_RUN_CONTEXT.get()

    def _remaining_run_budget_seconds(self) -> Optional[float]:
        run_context = self._current_run_context()
        if not run_context or run_context.deadline_monotonic is None:
            return None
        return max(0.0, run_context.deadline_monotonic - time.monotonic())

    def _scaled_timeout_cap(
        self,
        base_timeout_seconds: Optional[float],
        multiplier: float,
        minimum_if_base_is_large: float,
    ) -> Optional[float]:
        base = self._normalize_timeout(base_timeout_seconds)
        if base is None:
            return None
        cap = base * multiplier
        if base >= 1:
            cap = max(cap, minimum_if_base_is_large)
        return cap

    def _compute_timeout_window(
        self,
        timeout_stage: str,
        base_timeout_seconds: Optional[float],
        packet: Optional[FactPacket] = None,
        active_template: Optional[ActiveTemplate] = None,
        opinions: Optional[Sequence[MasterOpinion]] = None,
        attempt: int = 0,
    ) -> Optional[float]:
        base = self._normalize_timeout(base_timeout_seconds)
        remaining_budget = self._remaining_run_budget_seconds()

        if timeout_stage == "collector":
            dynamic = base
            if base is not None and remaining_budget is not None:
                cap = self._scaled_timeout_cap(base, multiplier=2.0, minimum_if_base_is_large=30.0) or base
                dynamic = max(base, min(cap, remaining_budget * 0.20))
        elif timeout_stage == "agent":
            complexity = 0.0
            if packet is not None:
                complexity += min(len(packet.verified_facts), 20) * 1.2
                complexity += min(len(packet.unresolved_items), 10) * 0.4
            if active_template is not None:
                complexity += min(len(active_template.required_claim_groups), 16) * 0.6
                complexity += min(len(active_template.blocked_if_missing), 8) * 0.5
            if base is not None:
                complexity += attempt * max(base * 0.20, 2.0)
                cap = self._scaled_timeout_cap(base, multiplier=1.5, minimum_if_base_is_large=20.0) or base
                dynamic = min(base + complexity, cap)
            else:
                dynamic = complexity or None
        elif timeout_stage == "synthesis":
            complexity = 0.0
            if packet is not None:
                complexity += min(len(packet.verified_facts), 20) * 0.2
            if opinions is not None:
                complexity += min(len(opinions), 12) * 0.8
            if base is not None:
                cap = self._scaled_timeout_cap(base, multiplier=1.75, minimum_if_base_is_large=10.0) or base
                dynamic = min(base + complexity, cap)
            else:
                dynamic = complexity or None
        elif timeout_stage == "publisher":
            complexity = 0.0
            if opinions is not None:
                complexity += min(len(opinions), 12) * 0.3
            if base is not None:
                cap = self._scaled_timeout_cap(base, multiplier=1.5, minimum_if_base_is_large=8.0) or base
                dynamic = min(base + complexity, cap)
            else:
                dynamic = complexity or None
        else:
            dynamic = base

        if remaining_budget is None:
            return dynamic

        budget_capped = max(0.25, remaining_budget - 0.25)
        if dynamic is None:
            return budget_capped
        return min(dynamic, budget_capped)

    def _summarize_agent_states(self, states: Dict[str, AgentRunState], total: int) -> Dict[str, int]:
        completed = sum(1 for state in states.values() if state.status == "completed")
        running = sum(1 for state in states.values() if state.status == "running")
        failed = sum(1 for state in states.values() if state.status == "failed")
        pending = max(0, total - completed - running - failed)
        return {
            "completed": completed,
            "running": running,
            "failed": failed,
            "pending": pending,
        }

    def _build_failed_fact_packet(self, symbol: str, stock_name: str, reason: str) -> FactPacket:
        return FactPacket(
            packet_id=f"fact-packet-{uuid.uuid4().hex[:12]}",
            symbol=symbol,
            stock_name=stock_name,
            generated_at=datetime.now().isoformat(),
            facts=[],
            evidence_ledger=[],
            verification_summary=VerificationSummary(
                publishable=False,
                critical_failures=[reason],
            ),
            unresolved_items=[reason],
            frozen=True,
        )

    def _build_blocked_report(
        self,
        symbol: str,
        stock_name: str,
        reason: str,
        asset_metadata: Optional[Dict[str, Any]] = None,
        packet: Optional[FactPacket] = None,
        agent_runs: Optional[List[AgentRunState]] = None,
    ) -> AnalysisReport:
        packet = packet or self._build_failed_fact_packet(symbol, stock_name, reason)
        active_template = self._compile_active_template(symbol, stock_name, asset_metadata or {})
        packet.asset_class = active_template.asset_class
        packet.sector_id = active_template.sector_override_id
        packet.active_template_id = active_template.template_id
        packet.active_context_ids = active_template.loaded_context_ids[:]

        unresolved_items = _dedupe_preserve_order(packet.unresolved_items + [reason])
        blocked_reasons = _dedupe_preserve_order([reason])
        missing_masters = (
            [run.master_id for run in agent_runs if run.status != "completed"]
            if agent_runs
            else self._get_masters_list()
        )

        return AnalysisReport(
            symbol=symbol,
            stock_name=stock_name,
            analysis_date=datetime.now().isoformat(),
            pipeline_status="blocked",
            report_mode="blocked",
            publishable=False,
            score_available=False,
            fact_packet_id=packet.packet_id,
            active_template_id=active_template.template_id,
            active_context_ids=active_template.loaded_context_ids[:],
            asset_class=active_template.asset_class,
            overall_score=None,
            rating="阻断",
            rating_emoji="⛔",
            master_opinions=[],
            debates=[],
            consensus_factors=[],
            disagreement_factors=[],
            risk_warnings=[reason],
            suitable_for=[],
            verified_facts=packet.verified_facts,
            verification_summary=packet.verification_summary,
            data_sources=self._collect_data_sources(packet),
            unresolved_items=unresolved_items,
            missing_masters=missing_masters,
            conflicted_claims=packet.verification_summary.conflicted_claim_ids[:],
            missing_critical_claim_groups=[],
            blocked_reasons=blocked_reasons,
            agent_runs=agent_runs or [],
            synthesis_engine="max_time_guard" if "max_time" in reason else "native_fallback",
            release_gate_passed=False,
            score_label="评分",
            score_confidence="low",
            score_explanation="本轮进入 blocked，评分需等待阻断原因处理后生成。",
        )

    async def _call_with_timeout(
        self,
        func: Callable[..., Any],
        timeout_seconds: Optional[float],
        timeout_label: str,
        timeout_stage: str = "generic",
        context_packet: Optional[FactPacket] = None,
        context_active_template: Optional[ActiveTemplate] = None,
        context_opinions: Optional[Sequence[MasterOpinion]] = None,
        context_attempt: int = 0,
        **kwargs: Any,
    ) -> Any:
        dynamic_timeout = self._compute_timeout_window(
            timeout_stage=timeout_stage,
            base_timeout_seconds=timeout_seconds,
            packet=context_packet,
            active_template=context_active_template,
            opinions=context_opinions,
            attempt=context_attempt,
        )
        if dynamic_timeout is None:
            return await self._maybe_call(func, **kwargs)
        if dynamic_timeout <= 0:
            raise TimeoutError(f"{timeout_label} timed out because no runtime budget remained")
        try:
            return await asyncio.wait_for(
                self._maybe_call(func, **kwargs),
                timeout=dynamic_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise TimeoutError(f"{timeout_label} timed out after {dynamic_timeout:g}s") from exc

    async def _emit_progress(self, stage: str, message: str, **payload: Any) -> None:
        timestamp = datetime.now().isoformat()
        run_context = self._current_run_context()
        event = {
            "stage": stage,
            "message": message,
            "timestamp": timestamp,
            **payload,
        }
        if run_context:
            event["run_id"] = run_context.run_id
            event["symbol"] = event.get("symbol", run_context.symbol)
            if run_context.max_time_seconds is not None:
                event["max_time_seconds"] = run_context.max_time_seconds
            remaining_budget = self._remaining_run_budget_seconds()
            if remaining_budget is not None:
                event["remaining_budget_seconds"] = round(remaining_budget, 3)

        print(f"[{timestamp}] [{stage}] {message}", flush=True)
        self.logger.info(json.dumps(event, ensure_ascii=False, sort_keys=True))
        if not self.progress_callback:
            return
        try:
            await self._maybe_call(
                self.progress_callback,
                event=event,
                stage=stage,
                message=message,
                timestamp=timestamp,
                **payload,
            )
        except Exception:
            pass

    async def _maybe_call(self, func: Callable[..., Any], **kwargs: Any) -> Any:
        call_kwargs = kwargs
        try:
            signature = inspect.signature(func)
        except (TypeError, ValueError):
            signature = None
        if signature is not None:
            params = signature.parameters.values()
            accepts_kwargs = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params)
            if not accepts_kwargs:
                accepted_names = {
                    name
                    for name, param in signature.parameters.items()
                    if param.kind in (
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    )
                }
                call_kwargs = {key: value for key, value in kwargs.items() if key in accepted_names}
        is_async_callable = inspect.iscoroutinefunction(func) or inspect.iscoroutinefunction(getattr(func, "__call__", None))
        if is_async_callable:
            result = func(**call_kwargs)
        else:
            result = await asyncio.to_thread(func, **call_kwargs)
        if inspect.isawaitable(result):
            return await result
        return result


if __name__ == "__main__":
    async def main() -> None:
        orchestrator = CouncilOrchestrator(output_format="text")
        report = await orchestrator.analyze("600519.SH", "贵州茅台")
        print(report.report_mode)
        print(report.unresolved_items[:5])

    asyncio.run(main())
