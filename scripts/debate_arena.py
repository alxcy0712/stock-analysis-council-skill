#!/usr/bin/env python3
"""
Debate Arena Module.

Debates are grounded in already-validated opinions and may not introduce
new numerical facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from scripts.orchestrator import DebateRound, MasterOpinion


@dataclass
class DebateSummary:
    total_debates: int
    resolutions: Dict[str, int]
    key_controversies: List[str]
    key_insights: List[str]


class DebateArena:
    """Builds grounded debates from validated committee outputs."""

    def __init__(self, max_rounds: int = 2):
        self.max_rounds = max_rounds

    async def identify_debate_topics(
        self,
        opinions: List[MasterOpinion],
        threshold: int = 20,
    ) -> List[Tuple[MasterOpinion, MasterOpinion, str]]:
        debates_needed: List[Tuple[MasterOpinion, MasterOpinion, str]] = []
        for index, left in enumerate(opinions):
            for right in opinions[index + 1:]:
                gap = abs(left.rating - right.rating)
                if gap < threshold:
                    continue
                bull, bear = (left, right) if left.rating >= right.rating else (right, left)
                debates_needed.append((bull, bear, self._determine_topic(bull, bear)))
        return debates_needed[: self.max_rounds]

    def _determine_topic(self, bull: MasterOpinion, bear: MasterOpinion) -> str:
        shared_claims = set(bull.key_claim_ids) & set(bear.key_claim_ids)
        if shared_claims:
            return "同一 Claim 的风险贴现分歧"
        return f"{bull.master_name} vs {bear.master_name} 解释分歧"

    async def conduct_debate(
        self,
        bull: MasterOpinion,
        bear: MasterOpinion,
        topic: str,
        round_num: int = 1,
    ) -> DebateRound:
        bull_arguments = [bull.thesis, *bull.catalysts[:2]]
        bear_arguments = [bear.anti_thesis, *bear.risks[:2]]
        gap = abs(bull.rating - bear.rating)
        resolution = "disagreement_remains" if gap >= 30 else "partial_consensus"
        return DebateRound(
            topic=topic,
            bull_opinion=bull,
            bear_opinion=bear,
            bull_arguments=[item for item in bull_arguments if item][:3],
            bear_arguments=[item for item in bear_arguments if item][:3],
            bull_challenges=[bear.anti_thesis] if bear.anti_thesis else [],
            bear_challenges=[bull.anti_thesis] if bull.anti_thesis else [],
            resolution=resolution,
            key_insight=f"Round {round_num}: only referenced claims already present in the fact packet.",
        )

    def summarize_debates(self, debates: List[DebateRound]) -> DebateSummary:
        resolutions = {
            "consensus": 0,
            "partial_consensus": 0,
            "disagreement_remains": 0,
        }
        key_controversies: List[str] = []
        key_insights: List[str] = []

        for debate in debates:
            resolution = debate.resolution or "disagreement_remains"
            resolutions[resolution] = resolutions.get(resolution, 0) + 1
            key_controversies.append(debate.topic)
            if debate.key_insight:
                key_insights.append(debate.key_insight)

        return DebateSummary(
            total_debates=len(debates),
            resolutions=resolutions,
            key_controversies=key_controversies,
            key_insights=key_insights,
        )
