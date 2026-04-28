"""
Stock Analysis Council - Fact-first multi-agent stock analysis framework.
"""

__version__ = "0.2.0"
__author__ = "Stock Analysis Council"

from scripts.batch_processor import BatchProcessor, BatchResult
from scripts.akshare_collector import AkshareCollector, DirectAkshareHttpBackend, build_akshare_collector
from scripts.orchestrator import (
    ActiveTemplate,
    AgentRunState,
    AnalysisReport,
    CouncilOrchestrator,
    DebateRound,
    EvidenceLedgerEntry,
    FactPacket,
    FactRecord,
    MasterOpinion,
    TemplateAssessment,
    VerificationSummary,
)
from scripts.progress_bridge import ChatProgressBridge, render_progress_markdown

__all__ = [
    "AgentRunState",
    "AkshareCollector",
    "ActiveTemplate",
    "DirectAkshareHttpBackend",
    "AnalysisReport",
    "BatchProcessor",
    "BatchResult",
    "CouncilOrchestrator",
    "DebateRound",
    "EvidenceLedgerEntry",
    "FactPacket",
    "FactRecord",
    "MasterOpinion",
    "TemplateAssessment",
    "VerificationSummary",
    "build_akshare_collector",
    "ChatProgressBridge",
    "render_progress_markdown",
]
