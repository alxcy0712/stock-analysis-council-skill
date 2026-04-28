# Evidence Override Format

`evidence_override.json` lets a host add supplemental evidence after the bundled structured collector runs. The orchestrator merges these rows into the same evidence ledger, then applies the normal source validation, dual-source verification rules, template gate, 12-seat gate, and scoring gate.

## JSON Shape

```json
{
  "asset_metadata": {
    "asset_class": "equity",
    "sector_override_id": "internet_platform"
  },
  "evidence_entries": [
    {
      "claim_id": "net_profit_ttm",
      "metric_key": "net_profit_ttm",
      "claim_group_id": "income_net_profit",
      "label": "年度净利润",
      "claim": "腾讯控股最新年报净利润",
      "value": "1940",
      "unit": "亿港元",
      "fact_type": "core_financial",
      "source_name": "Tencent IR annual report",
      "source_url": "https://static.www.tencent.com/uploads/2026/04/01/annual-report.pdf",
      "retrieved_at": "2026-04-27T12:00:00+08:00",
      "source_tier": "primary"
    }
  ]
}
```

## Required Fields

- `claim_id`: stable metric id, for example `pe_ttm`, `market_cap`, `revenue_ttm`, `net_profit_ttm`
- `metric_key`: usually same as `claim_id`
- `claim_group_id`: template gate group, for example `valuation_pe`, `market_cap`, `income_revenue`
- `label`: human-readable metric name
- `claim`: short factual claim
- `value`: normalized value string
- `fact_type`: controls verification requirement
- `source_name`: source display name
- `source_url`: real URL
- `retrieved_at`: ISO-like retrieval timestamp
- `source_tier`: `primary`, `secondary`, or `tertiary`

## Verification Requirements

- `core_financial`: `double_checked + primary source`
- `price`, `market_cap`, `valuation_input`, `policy`: `double_checked`
- `institutional_rating`, `industry_event`, `sentiment`, `technical_signal`: `double_checked`

`double_checked` requires at least 2 independent sources for the same `claim_id`. Values must match after normalization. Core financial facts additionally require at least 1 primary source such as company filings, exchange filings, or official IR disclosures.

## CLI Usage

```bash
python scripts/run_council.py 腾讯控股 \
  --platform workbuddy \
  --evidence-override evidence_override.json \
  --output summary
```

Recommended source mix for HK equities:

- Primary: HKEXnews, company IR, annual report PDFs
- Secondary: Eastmoney, Yahoo Finance, Reuters, Bloomberg, Sina, Tencent quote
- Tertiary: community sentiment and market discussion sources
