# Feishu Document Template for Stock Analysis Council

This document defines the standard format for generating investment analysis reports in Feishu.

## Document Structure

### 1. Header Section
- Title: `{StockName}({Symbol}) - 投资分析报告`
- Report generation timestamp
- Council branding

### 2. 📊 综合评级 (Summary Rating)
Table with score and confidence rows:
| 指标 | 结果 |
|------|------|
| **正式评分 / 研究评分** | XX/100 |
| **评分信心** | 高 / 中 / 低 |
| **推荐等级** | {emoji} {rating or N/A for draft} |
| **分析日期** | YYYY-MM-DD |

### 3. 🎯 执行摘要 (Executive Summary)
Brief paragraph summarizing the stock and the council's overall view.

**投资亮点** (3-4 bullet points):
- Key positive factor 1
- Key positive factor 2
- Key positive factor 3

**主要风险** (3-4 bullet points):
- Key risk 1
- Key risk 2
- Key risk 3

### 4. 🏛️ 12席评分表 (Master Score Table)

| 大师名称 | 评分 | 信心值 | 概述 |
|---|---:|---|---|
| 巴菲特 | XX/100 | 高/中/低 | 评分依据 and confidence rationale |

### 5. 🏛️ 大师委员会观点 (Master Council Opinions)

For each master:

#### {MasterName} | {Score}/100 {Emoji}
> "{Characteristic quote in their style}"

**核心观点**:
- Point 1
- Point 2
- Point 3

### 6. ⚔️ 关键分歧 (Key Disagreements)

Table format:
| 多方 (Master1+Master2) | 空方 (Master3) |
|------------------------|----------------|
| Bull argument 1 | Bear argument 1 |
| Bull argument 2 | Bear argument 2 |
| Bull argument 3 | Bear argument 3 |

**分歧结果**: 共识/无共识，评分方差 XX分

### 7. 🏁 最终裁决 (Final Verdict)

### 综合评分: XX/100
### 推荐等级: {emoji} {rating}

**评分计算**:
- 价值派(巴菲特+芒格+段永平): XX分
- 成长派(费雪+林奇): XX分
- 宏观派(马克斯+政策): XX分
- 空头派: XX分
- **加权平均: XX分**

### 8. ⚠️ 风险警示 (Risk Warnings)
Numbered list of 4-5 key risks.

### 9. 👤 适合投资者 (Investor Suitability)

#### ✅ 适合
- Investor type 1
- Investor type 2
- Investor type 3

#### ❌ 不适合
- Investor type 1
- Investor type 2
- Investor type 3

### 10. 🎯 操作建议 (Action Items)

Table format:
| 情况 | 建议 |
|------|------|
| 已持有 | Action for holders |
| 未持有 | Action for non-holders |
| 想买入 | Action for buyers |

### 11. 📌 关键观察指标 (Key Metrics to Watch)
Numbered list of 3-4 metrics.

### 12. Optional: Comparison Table
Compare with peer stocks using multi-column table.

### 13. Footer
---
*报告生成时间：YYYY-MM-DD*  
*Stock Analysis Council - 价值投资大师委员会*

## Master Definitions

### Warren Buffett
- **Focus**: Moat width, ROE, cash flow, margin of safety
- **Speaking style**: Simple, folksy, quote-worthy
- **Typical score range**: 70-90 for quality companies

### Charlie Munger
- **Focus**: Multi-disciplinary thinking, inversion, mental models
- **Speaking style**: Sharp, witty, direct
- **Typical score range**: 60-85

### Philip Fisher
- **Focus**: Growth potential, management quality, scuttlebutt
- **Speaking style**: Analytical, forward-looking
- **Typical score range**: 50-80

### Howard Marks
- **Focus**: Cycle positioning, second-level thinking, risk control
- **Speaking style**: Thoughtful, contrarian-aware
- **Typical score range**: 55-80

### 段永平 (Duan Yongping)
- **Focus**: Business model quality, corporate culture, "right thing"
- **Speaking style**: Simple, principle-based
- **Typical score range**: 65-90

### 政策观察者 (Policy Watcher)
- **Focus**: Policy tailwinds, regulatory environment, state support
- **Speaking style**: Macro-focused, policy-aware
- **Typical score range**: 40-95 (high variance)

### 大空头 (Master Bear)
- **Focus**: Risks, downside scenarios, value traps
- **Speaking style**: Contrarian, skeptical, warning-focused
- **Typical score range**: 30-70

## Rating Scale

| Score | Rating | Emoji | Description |
|-------|--------|-------|-------------|
| 95-100 | 极力推荐 | ⭐⭐⭐⭐⭐ | Strong buy, significant margin of safety |
| 80-94 | 推荐 | 🔶🔶🔶🔶 | Buy, meets investment criteria |
| 60-79 | 中性 | ➖➖➖ | Hold/neutral, no clear edge |
| 40-59 | 不推荐 | ▼▼▼ | Avoid, better opportunities elsewhere |
| 0-39 | 极力不推荐 | ❌❌❌❌❌ | Potential short candidate |

## Scoring Weights

```json
{
  "value_investors": 0.35,
  "growth_investors": 0.15,
  "macro_investors": 0.15,
  "policy": 0.15,
  "short_seller": 0.20
}
```

## Code Implementation

See `scripts/feishu_generator.py` for the implementation that generates Feishu-compatible markdown with proper table syntax.
