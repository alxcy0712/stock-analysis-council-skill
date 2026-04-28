#!/usr/bin/env python3
"""
Regression tests for Stock Analysis Council Skill 2.0.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import importlib
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

import scripts.orchestrator as orchestrator_module
from scripts.akshare_collector import (
    DEFAULT_REQUEST_HEADERS,
    AkshareCollector,
    DirectAkshareHttpBackend,
)
from scripts.batch_processor import BatchProcessor
from scripts.feishu_generator import FeishuDocGenerator
from scripts.orchestrator import CouncilOrchestrator
from scripts.progress_bridge import ChatProgressBridge, render_progress_markdown


def _entry(
    claim_id: str,
    metric_key: str,
    label: str,
    claim: str,
    value: str,
    fact_type: str,
    source_name: str,
    source_url: str,
    retrieved_at: str,
    source_tier: str,
    unit: str = "",
) -> Dict[str, Any]:
    return {
        "claim_id": claim_id,
        "metric_key": metric_key,
        "label": label,
        "claim": claim,
        "value": value,
        "unit": unit,
        "fact_type": fact_type,
        "source_name": source_name,
        "source_url": source_url,
        "retrieved_at": retrieved_at,
        "source_tier": source_tier,
    }


class FakeAkshareCN:
    def stock_zh_a_hist(self, **_: Any):
        return pd.DataFrame(
            [
                {"日期": "2026-04-07", "收盘": 10.80},
                {"日期": "2026-04-08", "收盘": 11.20},
            ]
        )

    def stock_zh_a_hist_tx(self, **_: Any):
        return pd.DataFrame(
            [
                {"date": "2026-04-07", "close": 10.80},
                {"date": "2026-04-08", "close": 11.20},
            ]
        )

    def stock_individual_info_em(self, **_: Any):
        return pd.DataFrame(
            [
                {"item": "最新", "value": 11.20},
                {"item": "总市值", "value": 217734402181.56},
                {"item": "市盈率TTM", "value": 5.61},
                {"item": "行业", "value": "银行Ⅱ"},
            ]
        )

    def stock_financial_abstract_ths(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "报告期": "2025",
                    "营业总收入": "174.1亿",
                    "净利润": "86.2亿",
                    "净资产收益率": "40.54%",
                }
            ]
        )

    def stock_profit_sheet_by_yearly_em(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "REPORT_DATE": "2025-12-31 00:00:00",
                    "NOTICE_DATE": "2026-03-21 00:00:00",
                    "TOTAL_OPERATE_INCOME": 17410000000.0,
                    "PARENT_NETPROFIT": 8620000000.0,
                }
            ]
        )

    def stock_financial_analysis_indicator(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "日期": "2025-12-31",
                    "净资产收益率(%)": 40.54,
                }
            ]
        )

    def stock_zh_a_disclosure_report_cninfo(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "代码": "000001",
                    "简称": "平安银行",
                    "公告标题": "2025年年度报告",
                    "公告时间": "2026-03-21",
                    "公告链接": "http://www.cninfo.com.cn/new/disclosure/detail?stockCode=000001&announcementId=123",
                }
            ]
        )


class FakeAkshareCNTencentFallback(FakeAkshareCN):
    def stock_zh_a_hist(self, **_: Any):
        raise RuntimeError("eastmoney push2his blocked")

    def stock_individual_info_em(self, **_: Any):
        raise RuntimeError("eastmoney push2 blocked")

    def stock_zh_a_hist_tx(self, **_: Any):
        return pd.DataFrame(
            [
                {"date": "2026-04-07", "close": 10.60},
                {"date": "2026-04-08", "close": 11.20},
            ]
        )

    def stock_zh_a_spot_tx(self, **_: Any):
        return pd.DataFrame(
            [
                {"item": "股票简称", "value": "平安银行"},
                {"item": "股票代码", "value": "000001"},
                {"item": "最新", "value": 11.28},
                {"item": "总市值", "value": 217734402181.56},
            ]
        )


class FakeAkshareCNRoeConflict(FakeAkshareCN):
    def stock_financial_analysis_indicator(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "日期": "2025-12-31",
                    "净资产收益率(%)": 34.10,
                }
            ]
        )


class FakeAkshareHK:
    def stock_hk_hist(self, **_: Any):
        return pd.DataFrame(
            [
                {"日期": "2026-04-01", "收盘": 496.60},
                {"日期": "2026-04-08", "收盘": 508.00},
            ]
        )

    def stock_hk_daily(self, **_: Any):
        return pd.DataFrame(
            [
                {"date": "2026-04-01", "close": 496.60},
                {"date": "2026-04-02", "close": 508.00},
            ]
        )

    def stock_hk_financial_indicator_em(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "总市值(港元)": 4464218000000.0,
                    "市盈率": 17.93,
                    "营业总收入": 751766000000.0,
                    "净利润": 224842000000.0,
                    "股东权益回报率(%)": 21.13,
                }
            ]
        )

    def stock_financial_hk_analysis_indicator_em(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "REPORT_DATE": "2025-12-31 00:00:00",
                    "OPERATE_INCOME": 751766000000.0,
                    "HOLDER_PROFIT": 224842000000.0,
                    "ROE_AVG": 21.13,
                }
            ]
        )

    def stock_financial_hk_report_em(self, **_: Any):
        return pd.DataFrame(
            [
                {
                    "REPORT_DATE": "2025-12-31 00:00:00",
                }
            ]
        )


class FakeAkshareCNResolver(FakeAkshareCN):
    def resolve_symbol(self, query: str):
        lookup = {
            "平安银行": {"market": "沪深京", "code": "000001", "name": "平安银行"},
            "000001": {"market": "沪深京", "code": "000001", "name": "平安银行"},
        }
        if query not in lookup:
            raise ValueError(query)
        return lookup[query]

    def lookup_symbol_name(self, market: str, code: str):
        if market == "沪深京" and code == "000001":
            return "平安银行"
        return ""


class FakeJsonFallbackResponse:
    def __init__(self, text: str):
        self.text = text

    def raise_for_status(self):
        return None

    def json(self):
        raise ValueError("invalid json payload")


class FakeCninfoFallbackSession:
    def __init__(self, response_text: str):
        self.headers: Dict[str, str] = {}
        self._response_text = response_text

    def post(self, *args: Any, **kwargs: Any):
        return FakeJsonFallbackResponse(self._response_text)


class FakeAkshareHKResolver(FakeAkshareHK):
    def resolve_symbol(self, query: str):
        lookup = {
            "腾讯控股": {"market": "港股", "code": "00700", "name": "腾讯控股"},
            "700": {"market": "港股", "code": "00700", "name": "腾讯控股"},
        }
        if query not in lookup:
            raise ValueError(query)
        return lookup[query]

    def lookup_symbol_name(self, market: str, code: str):
        if market == "港股" and code == "00700":
            return "腾讯控股"
        return ""


def make_draft_equity_evidence_entries() -> List[Dict[str, Any]]:
    return [
        _entry("price_close", "price_close", "最新股价", "最新股价为150元", "150", "price", "上交所公告", "https://www.sse.com.cn/disclosure/listedinfo/announcement/", "2026-04-07T09:00:00+08:00", "primary", "元"),
        _entry("price_close", "price_close", "最新股价", "最新股价为150元", "150", "price", "东方财富", "https://quote.eastmoney.com/sh600519.html", "2026-04-07T09:01:00+08:00", "secondary", "元"),
        _entry("price_close", "price_close", "最新股价", "最新股价为150元", "150", "price", "Yahoo Finance", "https://finance.yahoo.com/quote/600519.SS/", "2026-04-07T09:02:00+08:00", "secondary", "元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为1.9万亿元", "19000", "market_cap", "公司公告", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T09:03:00+08:00", "primary", "亿元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为1.9万亿元", "19000", "market_cap", "同花顺", "https://stockpage.10jqka.com.cn/600519/", "2026-04-07T09:04:00+08:00", "secondary", "亿元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为1.9万亿元", "19000", "market_cap", "Reuters", "https://www.reuters.com/markets/companies/600519.SS/", "2026-04-07T09:05:00+08:00", "secondary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为1700亿元", "1700", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T09:06:00+08:00", "primary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为1700亿元", "1700", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH600519", "2026-04-07T09:07:00+08:00", "secondary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为1700亿元", "1700", "core_financial", "Bloomberg", "https://www.bloomberg.com/quote/600519:CH", "2026-04-07T09:08:00+08:00", "secondary", "亿元"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为31%", "31", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T09:09:00+08:00", "primary", "%"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为31%", "31", "core_financial", "同花顺财务页", "https://basic.10jqka.com.cn/600519/finance.html", "2026-04-07T09:10:00+08:00", "secondary", "%"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为31%", "31", "core_financial", "Yahoo Finance", "https://finance.yahoo.com/quote/600519.SS/key-statistics/", "2026-04-07T09:11:00+08:00", "secondary", "%"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为22倍", "22", "valuation_input", "公司IR", "https://www.kweichowmoutai.com.cn/", "2026-04-07T09:12:00+08:00", "primary", "倍"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为22倍", "22", "valuation_input", "东方财富估值页", "https://quote.eastmoney.com/sh600519.html", "2026-04-07T09:13:00+08:00", "secondary", "倍"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为22倍", "22", "valuation_input", "Reuters", "https://www.reuters.com/markets/companies/600519.SS/", "2026-04-07T09:14:00+08:00", "secondary", "倍"),
        _entry("policy_support", "policy_support", "政策导向", "行业政策导向偏中性偏支持", "positive", "policy", "工信部公告", "https://www.miit.gov.cn/", "2026-04-07T09:15:00+08:00", "primary"),
        _entry("policy_support", "policy_support", "政策导向", "行业政策导向偏中性偏支持", "positive", "policy", "Reuters 政策追踪", "https://www.reuters.com/world/china/", "2026-04-07T09:16:00+08:00", "secondary"),
        _entry("institutional_view", "institutional_view", "机构观点", "机构一致预期偏正面", "above consensus", "institutional_rating", "Reuters Research", "https://www.reuters.com/markets/companies/600519.SS/", "2026-04-07T09:17:00+08:00", "secondary"),
        _entry("institutional_view", "institutional_view", "机构观点", "机构一致预期偏正面", "above consensus", "institutional_rating", "东方财富研报中心", "https://data.eastmoney.com/report/", "2026-04-07T09:18:00+08:00", "secondary"),
        _entry("trend_signal", "trend_signal", "趋势状态", "周线趋势维持强势", "bullish", "technical_signal", "东方财富行情", "https://quote.eastmoney.com/sh600519.html", "2026-04-07T09:19:00+08:00", "secondary"),
        _entry("trend_signal", "trend_signal", "趋势状态", "周线趋势维持强势", "bullish", "technical_signal", "同花顺行情", "https://stockpage.10jqka.com.cn/600519/", "2026-04-07T09:20:00+08:00", "secondary"),
        _entry("sentiment_signal", "sentiment_signal", "市场情绪", "市场情绪偏贪婪", "greed", "sentiment", "雪球热度", "https://xueqiu.com/S/SH600519", "2026-04-07T09:21:00+08:00", "tertiary"),
        _entry("sentiment_signal", "sentiment_signal", "市场情绪", "市场情绪偏贪婪", "greed", "sentiment", "东方财富股吧热度", "https://guba.eastmoney.com/list,600519.html", "2026-04-07T09:22:00+08:00", "secondary"),
    ]


def make_formal_equity_evidence_entries() -> List[Dict[str, Any]]:
    entries = make_draft_equity_evidence_entries()
    entries.extend(
        [
            _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为920亿元", "920", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T09:23:00+08:00", "primary", "亿元"),
            _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为920亿元", "920", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH600519", "2026-04-07T09:24:00+08:00", "secondary", "亿元"),
            _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为920亿元", "920", "core_financial", "Reuters", "https://www.reuters.com/markets/companies/600519.SS/", "2026-04-07T09:25:00+08:00", "secondary", "亿元"),
        ]
    )
    return entries


def make_platform_dual_checked_core_evidence_entries() -> List[Dict[str, Any]]:
    return [
        _entry("market_cap", "market_cap", "总市值", "总市值为33000亿港元", "33000", "market_cap", "腾讯证券", "https://gu.qq.com/hk00700/", "2026-04-07T11:00:00+08:00", "secondary", "亿港元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为33000亿港元", "33000", "market_cap", "Yahoo Finance", "https://finance.yahoo.com/quote/0700.HK/", "2026-04-07T11:01:00+08:00", "secondary", "亿港元"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为18倍", "18", "valuation_input", "东方财富估值页", "https://quote.eastmoney.com/hk/00700.html", "2026-04-07T11:02:00+08:00", "secondary", "倍"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为18倍", "18", "valuation_input", "Reuters", "https://www.reuters.com/markets/companies/0700.HK/", "2026-04-07T11:03:00+08:00", "secondary", "倍"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为6600亿元", "6600", "core_financial", "腾讯年报", "https://static.www.tencent.com/uploads/2026/04/annual-report.pdf", "2026-04-07T11:04:00+08:00", "primary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为6600亿元", "6600", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HKF10/pages/finance.html?code=00700", "2026-04-07T11:05:00+08:00", "secondary", "亿元"),
        _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为1750亿元", "1750", "core_financial", "腾讯年报", "https://static.www.tencent.com/uploads/2026/04/annual-report.pdf", "2026-04-07T11:06:00+08:00", "primary", "亿元"),
        _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为1750亿元", "1750", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HKF10/pages/finance.html?code=00700", "2026-04-07T11:07:00+08:00", "secondary", "亿元"),
    ]


def make_bank_partial_evidence_entries() -> List[Dict[str, Any]]:
    return [
        _entry("price_close", "price_close", "最新股价", "最新股价为7.2元", "7.2", "price", "上交所公告", "https://www.sse.com.cn/disclosure/listedinfo/announcement/", "2026-04-07T10:00:00+08:00", "primary", "元"),
        _entry("price_close", "price_close", "最新股价", "最新股价为7.2元", "7.2", "price", "东方财富", "https://quote.eastmoney.com/sh601398.html", "2026-04-07T10:01:00+08:00", "secondary", "元"),
        _entry("price_close", "price_close", "最新股价", "最新股价为7.2元", "7.2", "price", "Yahoo Finance", "https://finance.yahoo.com/quote/601398.SS/", "2026-04-07T10:02:00+08:00", "secondary", "元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为24000亿元", "24000", "market_cap", "公司公告", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T10:03:00+08:00", "primary", "亿元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为24000亿元", "24000", "market_cap", "同花顺", "https://stockpage.10jqka.com.cn/601398/", "2026-04-07T10:04:00+08:00", "secondary", "亿元"),
        _entry("market_cap", "market_cap", "总市值", "总市值为24000亿元", "24000", "market_cap", "Reuters", "https://www.reuters.com/markets/companies/601398.SS/", "2026-04-07T10:05:00+08:00", "secondary", "亿元"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为5.6倍", "5.6", "valuation_input", "公司IR", "https://www.icbc-ltd.com/", "2026-04-07T10:06:00+08:00", "primary", "倍"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为5.6倍", "5.6", "valuation_input", "东方财富估值页", "https://quote.eastmoney.com/sh601398.html", "2026-04-07T10:07:00+08:00", "secondary", "倍"),
        _entry("pe_ttm", "pe_ttm", "TTM PE", "TTM PE 为5.6倍", "5.6", "valuation_input", "Reuters", "https://www.reuters.com/markets/companies/601398.SS/", "2026-04-07T10:08:00+08:00", "secondary", "倍"),
        _entry("pb_ttm", "pb_ttm", "TTM PB", "TTM PB 为0.62倍", "0.62", "valuation_input", "公司IR", "https://www.icbc-ltd.com/", "2026-04-07T10:09:00+08:00", "primary", "倍"),
        _entry("pb_ttm", "pb_ttm", "TTM PB", "TTM PB 为0.62倍", "0.62", "valuation_input", "东方财富估值页", "https://quote.eastmoney.com/sh601398.html", "2026-04-07T10:10:00+08:00", "secondary", "倍"),
        _entry("pb_ttm", "pb_ttm", "TTM PB", "TTM PB 为0.62倍", "0.62", "valuation_input", "Reuters", "https://www.reuters.com/markets/companies/601398.SS/", "2026-04-07T10:11:00+08:00", "secondary", "倍"),
        _entry("dividend_yield", "dividend_yield", "股息率", "股息率为6.1%", "6.1", "valuation_input", "公司IR", "https://www.icbc-ltd.com/", "2026-04-07T10:12:00+08:00", "primary", "%"),
        _entry("dividend_yield", "dividend_yield", "股息率", "股息率为6.1%", "6.1", "valuation_input", "东方财富估值页", "https://quote.eastmoney.com/sh601398.html", "2026-04-07T10:13:00+08:00", "secondary", "%"),
        _entry("dividend_yield", "dividend_yield", "股息率", "股息率为6.1%", "6.1", "valuation_input", "Reuters", "https://www.reuters.com/markets/companies/601398.SS/", "2026-04-07T10:14:00+08:00", "secondary", "%"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为10.5%", "10.5", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T10:15:00+08:00", "primary", "%"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为10.5%", "10.5", "core_financial", "同花顺财务页", "https://basic.10jqka.com.cn/601398/finance.html", "2026-04-07T10:16:00+08:00", "secondary", "%"),
        _entry("roe_ttm", "roe_ttm", "TTM ROE", "TTM ROE 为10.5%", "10.5", "core_financial", "Yahoo Finance", "https://finance.yahoo.com/quote/601398.SS/key-statistics/", "2026-04-07T10:17:00+08:00", "secondary", "%"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为8100亿元", "8100", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T10:18:00+08:00", "primary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为8100亿元", "8100", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH601398", "2026-04-07T10:19:00+08:00", "secondary", "亿元"),
        _entry("revenue_ttm", "revenue_ttm", "TTM营收", "TTM营收为8100亿元", "8100", "core_financial", "Bloomberg", "https://www.bloomberg.com/quote/601398:CH", "2026-04-07T10:20:00+08:00", "secondary", "亿元"),
        _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为3600亿元", "3600", "core_financial", "公司年报", "https://www.sse.com.cn/disclosure/listedinfo/announcement/company/", "2026-04-07T10:21:00+08:00", "primary", "亿元"),
        _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为3600亿元", "3600", "core_financial", "东方财富财务页", "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH601398", "2026-04-07T10:22:00+08:00", "secondary", "亿元"),
        _entry("net_profit_ttm", "net_profit_ttm", "归母净利润", "TTM归母净利润为3600亿元", "3600", "core_financial", "Reuters", "https://www.reuters.com/markets/companies/601398.SS/", "2026-04-07T10:23:00+08:00", "secondary", "亿元"),
    ]


def make_publishable_evidence_entries() -> List[Dict[str, Any]]:
    return make_draft_equity_evidence_entries()


def _build_runner_narrative(
    report_mode_hint: str,
    persona_line: str,
    active_template_name: str,
    evidence_backed_thesis: List[str],
    counter_case: List[str],
    missing_data_impact: str,
    watch_items: List[str],
    seat_verdict: str,
) -> str:
    persona_stub = persona_line.split("：", 1)[0]
    thesis_text = " ".join(evidence_backed_thesis[:2])
    counter_text = " ".join(counter_case[:1])
    watch_text = "；".join(watch_items[:2])
    if report_mode_hint == "formal":
        return (
            f"{persona_stub}。在 {active_template_name} 模板下，我只引用冻结事实包中已经验证完成的 claim。"
            f" 当前证据显示：{thesis_text} 基于这些已验证事实，本席位暂列 {seat_verdict}。"
            f" 但我不会把风格化表达凌驾于证据之上，因此仍保留反向约束：{counter_text}"
            f" 这份判断只说明当前证据链可以支持 formal 候选，并不意味着可以跳过后续模板复核。"
            f" 接下来我会继续跟踪 {watch_text}，只要验证链削弱，就应立即回退并重验。"
        )
    return (
        f"{persona_stub}。{active_template_name} 模板关键数据未齐，因此我只能保留 draft。"
        f" 已验证事实：{thesis_text} 但仍需同步强调：{counter_text}"
        f" {missing_data_impact} 在缺口补齐前，我只继续跟踪 {watch_text}。"
    )


def make_valid_runner(
    fail_master: Optional[str] = None,
    invalid_master: Optional[str] = None,
    retry_once_master: Optional[str] = None,
):
    async def runner(
        master_id: str,
        fact_packet,
        active_template=None,
        template_assessment=None,
        report_mode_hint: str = "draft",
        attempt: int = 0,
        master_prompt: str = "",
        **_: Any,
    ):
        if master_id == fail_master:
            raise RuntimeError(f"{master_id} timeout")
        if master_id == retry_once_master and attempt == 0:
            raise RuntimeError(f"{master_id} transient error")
        if master_id == invalid_master:
            return {
                "score": 77,
                "confidence": "medium",
                "seat_verdict": "balanced",
            }

        verified_claim_ids = [fact.claim_id for fact in fact_packet.verified_facts[:3]]
        evidence_backed_thesis = [
            f"{claim_id} 已完成验证。"
            for claim_id in verified_claim_ids[:2]
        ]
        counter_case = (
            ["模板最低数据包仍有缺口，正式结论需要继续等待。"]
            if report_mode_hint == "draft"
            else ["即便进入 formal，也必须继续保留反向校验。"]
        )
        missing_labels = getattr(template_assessment, "missing_required_claim_groups", [])[:2]
        if missing_labels:
            missing_data_impact = "当前缺少关键模板组：" + "、".join(missing_labels) + "。"
        elif report_mode_hint == "draft":
            missing_data_impact = "当前仍有模板缺口，结论只能停留在研究阶段。"
        else:
            missing_data_impact = "活动模板最低数据包当前完整，可进入 formal 候选。"
        watch_items = [f"继续跟踪 {claim_id}" for claim_id in verified_claim_ids[:2]]
        persona_line = f"{master_id}视角：只引用冻结事实包"
        seat_verdict = "defer_formal_judgement" if report_mode_hint == "draft" else "constructive"
        seat_narrative = _build_runner_narrative(
            report_mode_hint=report_mode_hint,
            persona_line=persona_line,
            active_template_name=getattr(active_template, "display_name", "活动模板"),
            evidence_backed_thesis=evidence_backed_thesis,
            counter_case=counter_case,
            missing_data_impact=missing_data_impact,
            watch_items=watch_items,
            seat_verdict=seat_verdict,
        )
        return {
            "score": 76 + (hash(master_id) % 8),
            "confidence": "high" if report_mode_hint == "formal" else "medium",
            "seat_verdict": seat_verdict,
            "persona_line": persona_line,
            "verified_claim_ids": verified_claim_ids,
            "evidence_backed_thesis": evidence_backed_thesis,
            "counter_case": counter_case,
            "missing_data_impact": missing_data_impact,
            "watch_items": watch_items,
            "draft_mode_behavior": (
                "当前应以 draft 形式输出，强调事实、缺口与后续验证路径，不给正式投资结论。"
                if report_mode_hint == "draft"
                else "当前可进入 formal 候选状态，但仍需遵守事实优先和 claim 引用规则。"
            ),
            "seat_narrative": seat_narrative,
            "quote": f"{master_id} 仅消费冻结事实包与活动模板。",
        }

    return runner


async def test_fact_packet_rejects_placeholder_url():
    print("\n" + "=" * 60)
    print("🧪 TEST 1: 占位 URL 拒绝")
    print("=" * 60)

    council = CouncilOrchestrator(output_format="text")
    entries = make_formal_equity_evidence_entries()[:2]
    entries[0]["source_url"] = "https://example.com/fake"

    packet = council.build_fact_packet("600519.SH", "贵州茅台", entries)
    assert packet.verification_summary.publishable is False
    assert packet.verification_summary.invalid_evidence_reasons
    print("✅ 占位 URL 会阻断事实包发布")
    return True


async def test_core_financial_fact_requires_dual_check_with_primary_source():
    print("\n" + "=" * 60)
    print("🧪 TEST 2: 核心财务双检与主源门禁")
    print("=" * 60)

    council = CouncilOrchestrator(output_format="text")
    entries = [entry for entry in make_formal_equity_evidence_entries() if entry["claim_id"] == "revenue_ttm"][:2]
    entries[0] = dict(entries[0])
    entries[0]["source_name"] = "第三方财务数据库"
    entries[0]["source_url"] = "https://www.reuters.com/markets/companies/600519.SS/"
    entries[0]["source_tier"] = "secondary"
    entries[0]["is_primary_source"] = False
    packet = council.build_fact_packet("600519.SH", "贵州茅台", entries)

    assert packet.verification_summary.publishable is False
    assert "revenue_ttm" in packet.verification_summary.insufficient_claim_ids
    assert any("missing primary source" in fact.notes for fact in packet.facts)
    print("✅ 核心财务事实双检后仍要求主源复核")
    return True


async def test_context_assembly_loads_only_active_template():
    print("\n" + "=" * 60)
    print("🧪 TEST 3: 上下文按需装配")
    print("=" * 60)

    council = CouncilOrchestrator(output_format="text")
    active_template = council._compile_active_template(
        "601398.SH",
        "工商银行",
        {"asset_class": "equity", "sector_override_id": "bank"},
    )

    assert active_template.loaded_context_ids == ["fact_first_v2", "equity", "bank"]
    assert len(active_template.loaded_context_ids) == 3
    print("✅ 运行时只装配 global/base/active override 三层上下文")
    return True


async def test_cninfo_and_hkex_urls_infer_primary():
    print("\n" + "=" * 60)
    print("🧪 TEST 3B: 巨潮与港交所链接识别为主源")
    print("=" * 60)

    council = CouncilOrchestrator(output_format="text")
    assert council._infer_source_tier("http://www.cninfo.com.cn/new/disclosure/detail?x=1") == "primary"
    assert council._infer_source_tier("https://www1.hkexnews.hk/search/titlesearch.xhtml") == "primary"
    print("✅ cninfo / hkexnews URL 会被识别为 primary")
    return True


async def test_akshare_collector_builds_cn_draft_safe_payload():
    print("\n" + "=" * 60)
    print("🧪 TEST 3C: AkShare CN collector 产出 draft-safe evidence")
    print("=" * 60)

    collector = AkshareCollector(ak_module=FakeAkshareCN())
    payload = collector("000001.SZ", "平安银行")
    entries = payload["evidence_entries"]
    annual_notice_entries = [entry for entry in entries if entry["claim_id"] == "annual_report_notice_date"]
    trend_entries = [entry for entry in entries if entry["claim_id"] == "trend_signal"]

    assert payload["asset_metadata"]["sector_override_id"] == "bank"
    assert len(annual_notice_entries) == 2
    assert any(entry["source_tier"] == "primary" for entry in annual_notice_entries)
    assert len(trend_entries) == 2
    assert all(entry["value"] == "bullish" for entry in trend_entries)
    print("✅ A股 collector 可直接给事实包提供年报公告与双检趋势信号")
    return True


async def test_akshare_collector_adds_pe_and_filters_conflicting_roe():
    print("\n" + "=" * 60)
    print("🧪 TEST 3C2: A股 collector 补 PE 并过滤冲突 ROE 口径")
    print("=" * 60)

    collector = AkshareCollector(ak_module=FakeAkshareCNRoeConflict())
    payload = collector("000001.SZ", "平安银行")
    entries = payload["evidence_entries"]
    pe_entries = [entry for entry in entries if entry["claim_id"] == "pe_ttm"]
    roe_entries = [entry for entry in entries if entry["claim_id"] == "roe_ttm"]

    assert len(pe_entries) == 1
    assert pe_entries[0]["value"] == "5.61"
    assert len(roe_entries) == 1
    assert roe_entries[0]["source_name"] == "同花顺财务摘要"
    print("✅ A股 collector 会补齐市盈率，并跳过明显冲突的 ROE 次源")
    return True


async def test_cninfo_disclosure_query_parses_json_with_text_fallback():
    print("\n" + "=" * 60)
    print("🧪 TEST 3C3: cninfo 公告查询支持文本 JSON fallback")
    print("=" * 60)

    backend = DirectAkshareHttpBackend(
        session=FakeCninfoFallbackSession(
            '\ufeffcallback({"announcements":[{"secCode":"000001","secName":"平安银行","announcementTitle":"2025年年度报告","announcementTime":1774022400000,"announcementId":"123","orgId":"gssz0000001"}]})'
        )
    )
    backend._cninfo_stock_cache["沪深京"] = {"000001": "gssz0000001"}
    frame = backend.stock_zh_a_disclosure_report_cninfo(
        symbol="000001",
        market="沪深京",
        category="年报",
        start_date="20240101",
        end_date="20260415",
    )

    assert not frame.empty
    assert frame.iloc[0]["公告标题"] == "2025年年度报告"
    assert "announcementId=123" in frame.iloc[0]["公告链接"]
    print("✅ cninfo 返回 200 且 JSON 包裹在文本里时，collector 仍能完成解析")
    return True


async def test_akshare_collector_builds_hk_draft_safe_payload():
    print("\n" + "=" * 60)
    print("🧪 TEST 3D: AkShare HK collector 产出 draft-safe evidence")
    print("=" * 60)

    collector = AkshareCollector(ak_module=FakeAkshareHK())
    payload = collector("0700.HK", "腾讯控股")
    entries = payload["evidence_entries"]
    report_period_entries = [entry for entry in entries if entry["claim_id"] == "latest_annual_report_period"]
    trend_entries = [entry for entry in entries if entry["claim_id"] == "trend_signal"]

    assert payload["asset_metadata"]["sector_override_id"] == "internet_platform"
    assert len(report_period_entries) == 2
    assert all(entry["value"] == "2025-12-31" for entry in report_period_entries)
    assert len(trend_entries) == 2
    assert all(entry["value"] == "bullish" for entry in trend_entries)
    print("✅ 港股 collector 可在无网页搜索时继续产出 draft-safe 事实")
    return True


async def test_akshare_collector_accepts_direct_backend_without_python_package():
    print("\n" + "=" * 60)
    print("🧪 TEST 3E: Collector 默认后端可替换为直连 backend")
    print("=" * 60)

    collector = AkshareCollector(backend=FakeAkshareCN())
    payload = collector("000001.SZ", "平安银行")
    entries = payload["evidence_entries"]

    assert payload["asset_metadata"]["sector_override_id"] == "bank"
    assert any(entry["claim_id"] == "price_close" for entry in entries)
    assert len([entry for entry in entries if entry["claim_id"] == "trend_signal"]) == 2
    print("✅ Collector 不依赖额外 skill 链，替换直连 backend 后仍可产出完整 draft-safe 证据")
    return True


async def test_akshare_collector_falls_back_to_tencent_when_eastmoney_push_is_blocked():
    print("\n" + "=" * 60)
    print("🧪 TEST 3E2: 东方财富 push 接口阻断时切腾讯行情 fallback")
    print("=" * 60)

    collector = AkshareCollector(backend=FakeAkshareCNTencentFallback())
    payload = collector("000001.SZ", "平安银行")
    entries = payload["evidence_entries"]

    assert any(entry["claim_id"] == "price_close" and entry["source_name"] == "腾讯证券简版行情" for entry in entries)
    assert any(entry["claim_id"] == "market_cap" and entry["source_name"] == "腾讯证券简版行情" for entry in entries)
    assert any(entry["claim_id"] == "trend_signal" and entry["source_name"] == "腾讯证券A股日线" for entry in entries)
    print("✅ push2 被断开后，collector 仍可补回价格、市值、趋势三类事实")
    return True


async def test_akshare_collector_exposes_endpoint_diagnostics():
    print("\n" + "=" * 60)
    print("🧪 TEST 3E3: Collector 暴露端点失败诊断")
    print("=" * 60)

    collector = AkshareCollector(backend=FakeAkshareCNTencentFallback())
    payload = collector("000001.SZ", "平安银行")
    summary = payload.get("collector_diagnostics_summary", {})
    diagnostics = payload.get("collector_diagnostics", [])

    assert summary.get("error_count", 0) >= 2
    assert summary.get("fallback_count", 0) >= 2
    assert any(item.get("stage") == "stock_zh_a_hist" for item in diagnostics)
    assert any(item.get("error_message") == "eastmoney push2 blocked" for item in diagnostics)
    assert any(item.get("stage") == "collector_fallback_used" for item in diagnostics)
    print("✅ collector 会返回端点失败原因和 fallback 记录，宿主可直接写日志")
    return True


async def test_orchestrator_bootstraps_default_collector_when_host_omits_it():
    print("\n" + "=" * 60)
    print("🧪 TEST 3F: 宿主未注入 collector 时自动挂载默认 AkShare collector")
    print("=" * 60)

    original_builder = orchestrator_module._build_default_data_collector
    bootstrap_calls: List[Optional[float]] = []

    def fake_builder(timeout_seconds: Optional[float] = None, logger: Optional[Any] = None):
        bootstrap_calls.append(timeout_seconds)
        return lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()}

    orchestrator_module._build_default_data_collector = fake_builder
    try:
        council = CouncilOrchestrator(output_format="text")
        report = await council.analyze("600519.SH", "贵州茅台")
    finally:
        orchestrator_module._build_default_data_collector = original_builder

    assert bootstrap_calls
    assert council.using_default_data_collector is True
    assert report.report_mode == "draft"
    assert len(report.master_opinions) == 12
    assert all("No data collector or replay fact packet provided" not in item for item in report.unresolved_items)
    print("✅ 宿主漏传 data_collector 时，orchestrator 会优先尝试内置 AkShare collector")
    return True


async def test_orchestrator_aggregates_extra_evidence_providers():
    print("\n" + "=" * 60)
    print("🧪 TEST 3F2: Orchestrator 聚合追加 evidence providers")
    print("=" * 60)

    extra_entries = [
        entry
        for entry in make_formal_equity_evidence_entries()
        if entry["claim_id"] == "net_profit_ttm"
    ]

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
        evidence_providers=[
            lambda **_: {
                "provider_id": "manual_net_profit",
                "evidence_entries": extra_entries,
                "collector_diagnostics": [
                    {
                        "stage": "manual_net_profit",
                        "level": "info",
                        "message": "loaded supplemental net profit evidence",
                    }
                ],
            }
        ],
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "formal"
    assert any(fact.claim_id == "net_profit_ttm" for fact in report.verified_facts)
    assert any(item.get("stage") == "manual_net_profit" for item in report.collector_diagnostics)
    print("✅ 追加 provider 可补齐 AkShare 缺口并进入 formal 门禁")
    return True


async def test_evidence_override_path_is_loaded_as_provider():
    print("\n" + "=" * 60)
    print("🧪 TEST 3F3: evidence_override_path 导入人工证据")
    print("=" * 60)

    extra_entries = [
        entry
        for entry in make_formal_equity_evidence_entries()
        if entry["claim_id"] == "net_profit_ttm"
    ]
    with tempfile.TemporaryDirectory() as tmpdir:
        override_path = Path(tmpdir) / "evidence_override.json"
        override_path.write_text(
            json.dumps({"evidence_entries": extra_entries}, ensure_ascii=False),
            encoding="utf-8",
        )
        council = CouncilOrchestrator(
            output_format="text",
            data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
            evidence_override_path=str(override_path),
        )
        report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "formal"
    assert any(fact.claim_id == "net_profit_ttm" for fact in report.verified_facts)
    assert any(item.get("stage") == "evidence_override_loaded" for item in report.collector_diagnostics)
    print("✅ JSON override 可作为补充证据源进入统一验证链路")
    return True


async def test_orchestrator_resolves_cn_name_before_collection():
    print("\n" + "=" * 60)
    print("🧪 TEST 3G: 本地 collector 先解析 A 股名称")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=AkshareCollector(backend=FakeAkshareCNResolver()),
    )
    report = await council.analyze("平安银行")

    assert report.symbol == "000001.SZ"
    assert report.stock_name == "平安银行"
    assert report.verified_facts
    print("✅ 公司名可在本地结构化路由里先解析成 A 股代码")
    return True


async def test_orchestrator_resolves_hk_name_before_collection():
    print("\n" + "=" * 60)
    print("🧪 TEST 3H: 本地 collector 先解析港股名称")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=AkshareCollector(backend=FakeAkshareHKResolver()),
    )
    report = await council.analyze("腾讯控股")

    assert report.symbol == "00700.HK"
    assert report.stock_name == "腾讯控股"
    assert report.verified_facts
    print("✅ 公司名可在本地结构化路由里先解析成港股代码")
    return True


async def test_formal_analysis_requires_12_seats():
    print("\n" + "=" * 60)
    print("🧪 TEST 4: 12席完整正式发布")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="feishu_doc",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=make_valid_runner(),
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "formal"
    assert report.publishable is True
    assert report.release_gate_passed is True
    assert len(report.master_opinions) == 12
    assert not report.missing_masters
    assert report.active_context_ids == ["fact_first_v2", "equity", "generic_equity"]
    assert report.report_url and report.report_url.endswith("_formal_report.md")
    assert Path(report.report_url).exists()
    print("✅ 最低数据包齐全且12席完整时可正式发布")
    return True


async def test_missing_agent_blocks_publication():
    print("\n" + "=" * 60)
    print("🧪 TEST 5: 席位异常进入 blocked")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="feishu_doc",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=make_valid_runner(fail_master="policy"),
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.publishable is False
    assert report.report_mode == "blocked"
    assert "policy" in report.missing_masters
    assert report.rating == "阻断"
    assert report.report_url and report.report_url.endswith("_blocked_report.md")
    print("✅ 席位执行异常时进入 blocked，而不是伪装成 draft/formal")
    return True


async def test_retry_recovers_transient_failure():
    print("\n" + "=" * 60)
    print("🧪 TEST 6: 重试恢复临时失败")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        max_agent_retries=1,
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=make_valid_runner(retry_once_master="technical"),
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    technical_state = next(run for run in report.agent_runs if run.master_id == "technical")
    assert report.report_mode == "formal"
    assert report.publishable is True
    assert technical_state.status == "completed"
    assert technical_state.retry_count == 1
    print("✅ 临时错误经重试后可恢复正式发布")
    return True


async def test_invalid_schema_blocks_publication():
    print("\n" + "=" * 60)
    print("🧪 TEST 7: 非法 Seat Schema 阻断发布")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=make_valid_runner(invalid_master="retail"),
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.publishable is False
    assert report.report_mode == "blocked"
    assert "retail" in report.missing_masters
    assert any("retail" in item for item in report.unresolved_items)
    print("✅ 非法子任务输出会触发 blocked")
    return True


async def test_native_fallback_stays_grounded():
    print("\n" + "=" * 60)
    print("🧪 TEST 8: 原生 fallback 在 formal 下可用")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "formal"
    assert report.publishable is True
    assert report.synthesis_engine == "native_fallback"
    assert all(opinion.verified_claim_ids for opinion in report.master_opinions)
    assert all(250 <= len(opinion.seat_narrative) <= 400 for opinion in report.master_opinions)
    print("✅ 无外部 harness 时仍可基于冻结事实包输出 formal 结果")
    return True


async def test_subagent_runner_receives_structured_seat_task():
    print("\n" + "=" * 60)
    print("🧪 TEST 8B: seat runner 收到结构化 harness payload")
    print("=" * 60)

    captured: Dict[str, Any] = {}
    base_runner = make_valid_runner()

    async def runner(master_id: str, seat_task=None, **kwargs: Any):
        if master_id == "buffett":
            captured["seat_task"] = seat_task
        return await base_runner(master_id=master_id, seat_task=seat_task, **kwargs)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=runner,
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    seat_task = captured["seat_task"]
    assert report.report_mode == "formal"
    assert seat_task["protocol_version"] == orchestrator_module.HARNESS_PROTOCOL_VERSION
    assert seat_task["task_type"] == "seat_analysis"
    assert seat_task["master_id"] == "buffett"
    assert seat_task["fact_packet"]["verified_facts"]
    assert seat_task["runner_policy"]["input_mode"] == "seat_task_only"
    assert seat_task["runner_policy"]["network_access"] == "forbidden"
    assert "web_search" in seat_task["runner_policy"]["forbidden_actions"]
    assert seat_task["runner_policy"]["host_recommendations"]["disable_all_tools"] is True
    assert "frozen fact packet" in seat_task["runner_instructions"]["system_prompt"]
    assert "web fetch" in seat_task["master_prompt"].lower()
    assert seat_task["output_contract"]["required_fields"]
    print("✅ 外部 seat runner 可直接消费统一的 seat_task")
    return True


async def test_harness_synthesizer_receives_structured_synthesis_task():
    print("\n" + "=" * 60)
    print("🧪 TEST 8C: synthesis harness 收到结构化 payload")
    print("=" * 60)

    captured: Dict[str, Any] = {}

    async def harness(synthesis_task=None, **_: Any):
        captured["synthesis_task"] = synthesis_task
        return {"engine": "recording_harness"}

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        harness_synthesizer=harness,
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    synthesis_task = captured["synthesis_task"]
    assert report.synthesis_engine == "recording_harness"
    assert synthesis_task["protocol_version"] == orchestrator_module.HARNESS_PROTOCOL_VERSION
    assert synthesis_task["task_type"] == "synthesis_status"
    assert synthesis_task["fact_packet"]["verified_fact_count"] > 0
    assert len(synthesis_task["opinions"]) == 12
    print("✅ 外部 synthesis harness 可直接消费统一的 synthesis_task")
    return True


async def test_draft_fallback_keeps_12_seats_active():
    print("\n" + "=" * 60)
    print("🧪 TEST 9: 最低数据包缺失时稳定输出 draft")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "draft"
    assert report.publishable is False
    assert report.score_available is True
    assert report.overall_score is not None
    assert report.score_label == "研究评分"
    assert report.score_confidence == "low"
    assert len(report.master_opinions) == 12
    assert report.missing_critical_claim_groups == ["income_net_profit"]
    assert all("归母净利润" in opinion.missing_data_impact for opinion in report.master_opinions)
    assert all(120 <= len(opinion.seat_narrative) <= 220 for opinion in report.master_opinions)
    print("✅ 关键数据缺失时会降为 draft，且12席全部保留")
    return True


async def test_bank_template_missing_packet_stays_draft():
    print("\n" + "=" * 60)
    print("🧪 TEST 10: 银行模板最低数据包缺失禁止 formal")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {
            "evidence_entries": make_bank_partial_evidence_entries(),
            "asset_metadata": {"asset_class": "equity", "sector_override_id": "bank"},
        },
    )
    report = await council.analyze("601398.SH", "工商银行")

    assert report.report_mode == "draft"
    assert report.active_template_id == "equity:bank"
    assert "asset_quality_npl" in report.missing_critical_claim_groups
    assert "operations_nim" in report.missing_critical_claim_groups
    assert "capital_adequacy" in report.missing_critical_claim_groups
    assert len(report.master_opinions) == 12
    assert any("不良贷款率" in opinion.missing_data_impact for opinion in report.master_opinions)
    print("✅ 银行模板缺关键质量/资本/息差数据时只允许 draft")
    return True


async def test_platform_dual_checked_core_packet_can_publish_formal_with_quality_gaps():
    print("\n" + "=" * 60)
    print("🧪 TEST 10B: 互联网平台核心双源通过时允许 formal")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {
            "evidence_entries": make_platform_dual_checked_core_evidence_entries(),
            "asset_metadata": {"asset_class": "equity", "sector_override_id": "internet_platform"},
        },
    )
    report = await council.analyze("00700.HK", "腾讯控股")
    payload = council.report_to_dict(report)

    assert report.report_mode == "formal"
    assert report.release_gate_passed is True
    assert report.overall_score is not None
    assert report.missing_critical_claim_groups == []
    assert payload["quality_data_gaps"] == [
        {"claim_group_id": "user_growth", "label": "用户增长数据"},
        {"claim_group_id": "arpu", "label": "ARPU（每用户平均收入）"},
        {"claim_group_id": "regulation_update", "label": "最新监管政策变化"},
    ]
    assert all(fact.required_check_status == "double_checked" for fact in report.verified_facts)
    print("✅ 互联网平台质量项缺失会披露为质量缺口，但不会阻断 formal")
    return True


async def test_feishu_generator_keeps_claim_traceability_and_draft_safety():
    print("\n" + "=" * 60)
    print("🧪 TEST 11: Markdown 保留 Claim Traceability 且遵守 Draft 安全边界")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
    )
    report = await council.analyze("600519.SH", "贵州茅台")
    generator = FeishuDocGenerator()
    content = generator.generate_report(council._report_to_dict(report))

    assert "## ✅ Verified Facts" in content
    assert "## Missing Critical Data" in content
    assert "## 🏛️ 12席委员会观点" in content
    assert "`price_close`" in content
    assert "## 🏁 最终评分 / 评级 / 建议" not in content
    assert "目标价" not in content
    print("✅ Draft Markdown 先事实后观点，且不泄露 formal 输出字段")
    return True


async def test_draft_report_includes_research_score_confidence_and_data_gaps():
    print("\n" + "=" * 60)
    print("🧪 TEST 11B: Draft 报告展示研究评分、信心值与数据缺口")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
    )
    report = await council.analyze("600519.SH", "贵州茅台")
    payload = council.report_to_dict(report)
    generator = FeishuDocGenerator()
    content = generator.generate_report(payload)

    assert report.report_mode == "draft"
    assert payload["score_available"] is True
    assert payload["overall_score"] is not None
    assert payload["score_label"] == "研究评分"
    assert payload["score_confidence"] == "low"
    assert payload["draft_diagnostics"]["score_disclosure"] == "research_score"
    assert payload["draft_diagnostics"]["missing_critical_data"]
    assert payload["draft_diagnostics"]["unstable_data_points"]
    assert any(
        item["required_check_status"] == "double_checked"
        and item["requires_primary_source"] is True
        for item in payload["draft_diagnostics"]["missing_critical_data"]
    )
    assert "## Draft 诊断" in content
    assert "评分状态：研究评分" in content
    assert "研究评分 |" in content
    assert "评分信心 | 低" in content
    assert "## 🏛️ 12席评分表" in content
    assert "| 大师名称 | 评分 | 信心值 | 概述 |" in content
    assert "巴菲特" in content
    assert "数据缺口" in content
    assert "要求：double_checked + primary source" in content
    assert "不稳定数据点" in content
    assert "最终评分 | N/A" not in content
    print("✅ Draft 报告展示研究评分、信心值，并列出数据缺口")
    return True


async def test_run_council_platform_defaults_choose_document_output():
    print("\n" + "=" * 60)
    print("🧪 TEST 11C: CLI 平台默认输出格式")
    print("=" * 60)

    from scripts.run_council import _build_arg_parser, _resolve_report_format

    feishu_args = argparse.Namespace(platform="feishu", report_format=None)
    workbuddy_args = argparse.Namespace(platform="workbuddy", report_format=None)
    explicit_args = argparse.Namespace(platform="workbuddy", report_format="text")
    parsed_args = _build_arg_parser().parse_args(
        ["腾讯控股", "--platform", "workbuddy", "--evidence-override", "override.json"]
    )

    assert _resolve_report_format(feishu_args) == "feishu_doc"
    assert _resolve_report_format(workbuddy_args) == "markdown_doc"
    assert _resolve_report_format(explicit_args) == "text"
    assert parsed_args.evidence_override == "override.json"
    print("✅ CLI 会按平台选择默认文档输出，显式 report-format 优先")
    return True


async def test_markdown_doc_output_writes_local_report():
    print("\n" + "=" * 60)
    print("🧪 TEST 11D: markdown_doc 输出本地 Markdown")
    print("=" * 60)

    with tempfile.TemporaryDirectory() as tmpdir:
        council = CouncilOrchestrator(
            output_format="markdown_doc",
            report_dir=tmpdir,
            data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
        )
        report = await council.analyze("600519.SH", "贵州茅台")
        report_path = Path(report.report_url or "")

        assert report.report_mode == "draft"
        assert report_path.exists()
        assert report_path.name == "600519.SH_draft_report.md"
        assert "## Draft 诊断" in report_path.read_text(encoding="utf-8")
    print("✅ 非飞书平台可生成本地 Markdown 文档")
    return True


async def test_feishu_doc_publisher_sends_without_local_report_when_successful():
    print("\n" + "=" * 60)
    print("🧪 TEST 11E: feishu_doc publisher 成功时直接发送")
    print("=" * 60)

    published: Dict[str, Any] = {}

    async def publisher(**kwargs: Any):
        published.update(kwargs)
        return {"doc_url": "https://feishu.example/doc/600519"}

    with tempfile.TemporaryDirectory() as tmpdir:
        council = CouncilOrchestrator(
            output_format="feishu_doc",
            report_dir=tmpdir,
            feishu_publisher=publisher,
            data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
        )
        report = await council.analyze("600519.SH", "贵州茅台")

        assert report.report_mode == "draft"
        assert report.report_url == "https://feishu.example/doc/600519"
        assert published["title"] == "贵州茅台(600519.SH) - 投资分析报告"
        assert "## 🏛️ 12席评分表" in published["markdown"]
        assert list(Path(tmpdir).glob("*.md")) == []
    print("✅ Feishu publisher 成功时直接发送 markdown 并返回远端 URL")
    return True


async def test_feishu_doc_publisher_failure_falls_back_to_local_report():
    print("\n" + "=" * 60)
    print("🧪 TEST 11F: feishu_doc publisher 失败时本地兜底")
    print("=" * 60)

    async def publisher(**_: Any):
        raise RuntimeError("remote publisher unavailable")

    with tempfile.TemporaryDirectory() as tmpdir:
        council = CouncilOrchestrator(
            output_format="feishu_doc",
            report_dir=tmpdir,
            feishu_publisher=publisher,
            data_collector=lambda **_: {"evidence_entries": make_draft_equity_evidence_entries()},
        )
        report = await council.analyze("600519.SH", "贵州茅台")
        report_path = Path(report.report_url or "")

        assert report.report_mode == "draft"
        assert report_path.exists()
        assert report_path.parent == Path(tmpdir)
        assert report_path.name == "600519.SH_draft_report.md"
    print("✅ Feishu publisher 异常时保留本地 markdown 兜底")
    return True


async def test_batch_processor_filters_non_formal_reports():
    print("\n" + "=" * 60)
    print("🧪 TEST 12: Batch 仅纳入 formal 报告")
    print("=" * 60)

    processor = BatchProcessor(
        output_format="text",
        orchestrator_kwargs={
            "data_collector": lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
            "subagent_runner": make_valid_runner(fail_master="policy"),
        },
    )
    result = await processor.analyze_pool(["600519.SH"])
    assert result.reports == []
    assert result.ranking == []
    print("✅ 批量排名会过滤 blocked/draft 报告")
    return True


async def test_agent_timeout_enters_blocked_instead_of_hanging():
    print("\n" + "=" * 60)
    print("🧪 TEST 13: 席位超时会被切断并进入 blocked")
    print("=" * 60)

    async def slow_runner(**_: Any):
        await asyncio.sleep(0.05)
        return {"score": 80}

    council = CouncilOrchestrator(
        output_format="text",
        max_time_seconds=0.50,
        agent_timeout_seconds=0.01,
        heartbeat_interval_seconds=0.005,
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=slow_runner,
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "blocked"
    assert all(run.status == "failed" for run in report.agent_runs)
    assert any("timed out" in item for item in report.unresolved_items)
    print("✅ 单席位超时不会无限等待，而是收敛为 blocked")
    return True


async def test_sync_collector_timeout_is_enforced():
    print("\n" + "=" * 60)
    print("🧪 TEST 14: 同步 collector 也会被 timeout 约束")
    print("=" * 60)

    def slow_collector(**_: Any):
        time.sleep(0.05)
        return {"evidence_entries": make_formal_equity_evidence_entries()}

    council = CouncilOrchestrator(
        output_format="text",
        max_time_seconds=0.02,
        collector_timeout_seconds=0.01,
        heartbeat_interval_seconds=0,
        data_collector=slow_collector,
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "blocked"
    assert not report.master_opinions
    assert any("data collection failed" in item for item in report.unresolved_items)
    print("✅ 同步 collector 不会卡住事件循环，timeout 后会稳定阻断")
    return True


async def test_blocked_report_exposes_fact_gate_diagnostics():
    print("\n" + "=" * 60)
    print("🧪 TEST 14B: blocked 报告直接暴露事实门禁诊断")
    print("=" * 60)

    council = CouncilOrchestrator(
        output_format="text",
        data_collector=lambda **_: {
            "evidence_entries": [
                _entry(
                    "revenue_ttm",
                    "revenue_ttm",
                    "TTM营收",
                    "TTM营收为1700亿元",
                    "1700",
                    "core_financial",
                    "东方财富财务页",
                    "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SZ000002",
                    "2026-04-15T12:12:00+08:00",
                    "secondary",
                    "亿元",
                ),
                _entry(
                    "revenue_ttm",
                    "revenue_ttm",
                    "TTM营收",
                    "TTM营收为1700亿元",
                    "1700",
                    "core_financial",
                    "同花顺财务摘要",
                    "https://basic.10jqka.com.cn/000002/finance.html",
                    "2026-04-15T12:12:01+08:00",
                    "secondary",
                    "亿元",
                ),
            ]
        },
    )
    report = await council.analyze("000002.SZ", "万科A")
    payload = council.report_to_dict(report)
    blocked_diagnostics = payload.get("blocked_diagnostics", {})

    assert report.report_mode == "blocked"
    assert blocked_diagnostics.get("category") == "fact_verification"
    assert blocked_diagnostics.get("council_status") == "skipped"
    assert blocked_diagnostics.get("claim_failures", [])[0]["claim_id"] == "revenue_ttm"
    assert "12 席 fanout 已跳过" in blocked_diagnostics.get("summary", "")
    print("✅ blocked 输出会直接说明 fanout 跳过、claim 阻断点和下一步动作")
    return True


async def test_progress_callback_receives_liveness_events():
    print("\n" + "=" * 60)
    print("🧪 TEST 15: 进度回调可收到活性事件")
    print("=" * 60)

    events: List[Dict[str, Any]] = []

    def capture_progress(event: Dict[str, Any], **_: Any):
        events.append(event)

    council = CouncilOrchestrator(
        output_format="text",
        heartbeat_interval_seconds=0.005,
        progress_callback=capture_progress,
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    stages = {event.get("stage") for event in events}
    assert report.report_mode == "formal"
    assert "analysis_started" in stages
    assert "seat_completed" in stages
    assert "council_completed" in stages
    assert "analysis_completed" in stages
    print("✅ 外部宿主可以通过 progress callback 感知长任务进度")
    return True


async def test_chat_progress_bridge_throttles_heartbeats_for_hosted_chat():
    print("\n" + "=" * 60)
    print("🧪 TEST 16: 聊天进度桥接器会节流心跳并保留关键检查点")
    print("=" * 60)

    sent_messages: List[Dict[str, Any]] = []
    clock = {"value": 0.0}

    async def sender(markdown: str, event: Dict[str, Any], **_: Any):
        sent_messages.append({"markdown": markdown, "stage": event.get("stage")})

    bridge = ChatProgressBridge(
        sender=sender,
        interval_seconds=10.0,
        now_func=lambda: clock["value"],
    )

    await bridge(
        event={
            "stage": "collect_started",
            "message": "00700.HK collecting and freezing fact packet",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "timestamp": "2026-04-08T16:28:00+08:00",
        }
    )
    clock["value"] = 1.0
    await bridge(
        event={
            "stage": "seat_completed",
            "message": "00700.HK seat buffett completed",
            "symbol": "00700.HK",
            "completed_seats": 1,
            "total_seats": 12,
            "timestamp": "2026-04-08T16:28:01+08:00",
        }
    )
    clock["value"] = 2.0
    await bridge(
        event={
            "stage": "council_heartbeat",
            "message": "00700.HK council heartbeat: 4/12 completed, 4 running, 0 failed",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "completed_seats": 4,
            "running_seats": 4,
            "failed_seats": 0,
            "pending_seats": 4,
            "total_seats": 12,
            "timestamp": "2026-04-08T16:28:02+08:00",
        }
    )
    clock["value"] = 5.0
    await bridge(
        event={
            "stage": "council_heartbeat",
            "message": "00700.HK council heartbeat: 5/12 completed, 4 running, 0 failed",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "completed_seats": 5,
            "running_seats": 4,
            "failed_seats": 0,
            "pending_seats": 3,
            "total_seats": 12,
            "timestamp": "2026-04-08T16:28:05+08:00",
        }
    )
    clock["value"] = 12.0
    await bridge(
        event={
            "stage": "council_heartbeat",
            "message": "00700.HK council heartbeat: 8/12 completed, 3 running, 0 failed",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "completed_seats": 8,
            "running_seats": 3,
            "failed_seats": 0,
            "pending_seats": 1,
            "total_seats": 12,
            "timestamp": "2026-04-08T16:28:12+08:00",
        }
    )
    clock["value"] = 13.0
    await bridge(
        event={
            "stage": "analysis_completed",
            "message": "00700.HK analysis completed as draft",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "report_mode": "draft",
            "report_url": "reports/00700.HK_draft_report.md",
            "timestamp": "2026-04-08T16:28:13+08:00",
        }
    )

    forwarded_stages = [item["stage"] for item in sent_messages]
    assert forwarded_stages == [
        "collect_started",
        "council_heartbeat",
        "council_heartbeat",
        "analysis_completed",
    ]
    assert "8/12 已完成" in sent_messages[2]["markdown"]
    assert "reports/00700.HK_draft_report.md" in sent_messages[3]["markdown"]
    print("✅ 宿主可按 10 秒节流推送飞书/聊天进度，不会被 seat 级噪声刷屏")
    return True


async def test_render_progress_markdown_includes_stage_and_counts():
    print("\n" + "=" * 60)
    print("🧪 TEST 17: 进度渲染会保留阶段与席位计数")
    print("=" * 60)

    markdown = render_progress_markdown(
        {
            "stage": "council_heartbeat",
            "message": "00700.HK council heartbeat: 8/12 completed, 3 running, 0 failed",
            "symbol": "00700.HK",
            "stock_name": "腾讯控股",
            "completed_seats": 8,
            "running_seats": 3,
            "failed_seats": 0,
            "pending_seats": 1,
            "total_seats": 12,
            "timestamp": "2026-04-08T16:28:12+08:00",
        }
    )

    assert "腾讯控股 (00700.HK)" in markdown
    assert "阶段 2 / 评议进行中" in markdown
    assert "8/12 已完成" in markdown
    print("✅ 飞书聊天进度文本会保留当前阶段和委员会进度")
    return True


async def test_render_progress_markdown_includes_blocked_diagnostics():
    print("\n" + "=" * 60)
    print("🧪 TEST 17B: 进度渲染会展示 blocked 诊断")
    print("=" * 60)

    markdown = render_progress_markdown(
        {
            "stage": "analysis_completed",
            "message": "000002.SZ analysis completed as blocked; 万科A本轮在事实验证门禁收敛为 blocked",
            "symbol": "000002.SZ",
            "stock_name": "万科A",
            "report_mode": "blocked",
            "timestamp": "2026-04-15T12:12:25+08:00",
            "blocked_diagnostics": {
                "category_label": "事实验证阻断",
                "council_status_label": "已跳过",
                "verified_facts_count": 0,
                "claim_failures": [
                    {
                        "claim_id": "price_close",
                        "issue": "requires double_checked",
                    }
                ],
            },
        }
    )

    assert "事实验证阻断" in markdown
    assert "委员会：已跳过" in markdown
    assert "首要阻断：price_close" in markdown
    print("✅ 聊天进度文本会直接显示 blocked 类型和首要 claim 阻断点")
    return True


async def test_render_progress_markdown_includes_draft_diagnostics():
    print("\n" + "=" * 60)
    print("🧪 TEST 17C: 进度渲染会展示 draft 诊断")
    print("=" * 60)

    markdown = render_progress_markdown(
        {
            "stage": "analysis_completed",
            "message": "600519.SH analysis completed as draft",
            "symbol": "600519.SH",
            "stock_name": "贵州茅台",
            "report_mode": "draft",
            "draft_diagnostics": {
                "score_disclosure": "research_score",
                "score_label": "研究评分",
                "score_confidence": "low",
                "overall_score": 73,
                "reasons": ["活动模板最低数据包未齐。"],
                "missing_critical_data": [
                    {
                        "claim_group_id": "valuation",
                        "label": "估值输入",
                        "issue": "缺少可用于 formal 的双源证据链。",
                        "required_check_status": "double_checked",
                        "requires_primary_source": False,
                    }
                ],
            },
        }
    )

    assert "结果：draft" in markdown
    assert "评分：研究评分 73/100（信心：低）" in markdown
    assert "Draft 原因：活动模板最低数据包未齐。" in markdown
    assert "数据缺口：估值输入" in markdown
    assert "要求：double_checked" in markdown
    print("✅ 聊天进度文本会直接显示 draft 研究评分、信心值和首要数据缺口")
    return True


async def test_max_time_guard_blocks_run_level_deadlock():
    print("\n" + "=" * 60)
    print("🧪 TEST 18: max_time 会兜住整次分析")
    print("=" * 60)

    async def slow_runner(**_: Any):
        await asyncio.sleep(0.05)
        return {"score": 80}

    council = CouncilOrchestrator(
        output_format="text",
        max_time_seconds=0.03,
        agent_timeout_seconds=1.0,
        heartbeat_interval_seconds=0.005,
        data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        subagent_runner=slow_runner,
    )
    report = await council.analyze("600519.SH", "贵州茅台")

    assert report.report_mode == "blocked"
    assert any("max_time" in item for item in report.unresolved_items)
    assert report.synthesis_engine == "max_time_guard"
    print("✅ 即便阶段超时没先触发，整次 run 也会被 max_time 兜住")
    return True


async def test_logs_are_written_and_old_logs_are_compressed():
    print("\n" + "=" * 60)
    print("🧪 TEST 19: 日志写盘且旧日志自动压缩")
    print("=" * 60)

    with tempfile.TemporaryDirectory() as temp_dir:
        old_log = Path(temp_dir) / "stock_analysis_council.log.2026-04-01"
        old_log.write_text("legacy log\n", encoding="utf-8")
        old_mtime = time.time() - (4 * 86400)
        os.utime(old_log, (old_mtime, old_mtime))

        council = CouncilOrchestrator(
            output_format="text",
            log_dir=temp_dir,
            log_compress_after_days=3,
            log_backup_days=14,
            heartbeat_interval_seconds=0,
            data_collector=lambda **_: {"evidence_entries": make_formal_equity_evidence_entries()},
        )
        report = await council.analyze("600519.SH", "贵州茅台")

        current_log = Path(temp_dir) / "stock_analysis_council.log"
        compressed_log = Path(f"{old_log}.gz")
        assert report.report_mode == "formal"
        assert current_log.exists()
        assert current_log.read_text(encoding="utf-8")
        assert compressed_log.exists()
        assert not old_log.exists()
    print("✅ 当前日志会落盘，3 天前的滚动日志会自动 gzip 压缩")
    return True


async def test_logs_include_collector_endpoint_errors():
    print("\n" + "=" * 60)
    print("🧪 TEST 19B: 日志包含 collector 端点错误")
    print("=" * 60)

    with tempfile.TemporaryDirectory() as temp_dir:
        council = CouncilOrchestrator(
            output_format="text",
            log_dir=temp_dir,
            heartbeat_interval_seconds=0,
            data_collector=AkshareCollector(backend=FakeAkshareCNTencentFallback()),
        )
        report = await council.analyze("000001.SZ", "平安银行")

        current_log = Path(temp_dir) / "stock_analysis_council.log"
        log_text = current_log.read_text(encoding="utf-8")
        payload = council.report_to_dict(report)
        summary = payload.get("collector_diagnostics_summary", {})

        assert current_log.exists()
        assert "\"stage\": \"collector_diagnostics_summary\"" in log_text
        assert "eastmoney push2his blocked" in log_text
        assert "eastmoney push2 blocked" in log_text
        assert summary.get("error_count", 0) >= 2
        assert summary.get("fallback_count", 0) >= 2
    print("✅ 服务端日志可直接看到 collector 失败原因和 fallback 摘要")
    return True


def _dependency_snapshot(module_name: str) -> Dict[str, Any]:
    try:
        module = importlib.import_module(module_name)
        return {
            "installed": True,
            "version": getattr(module, "__version__", "unknown"),
        }
    except Exception as exc:
        return {
            "installed": False,
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def _summarize_value(value: Any, max_rows: int = 2, max_columns: int = 8) -> Dict[str, Any]:
    if value is None:
        return {"kind": "none"}
    if hasattr(value, "columns") and hasattr(value, "head"):
        preview_columns = list(value.columns[:max_columns])
        preview_rows: List[Dict[str, Any]] = []
        if not getattr(value, "empty", True):
            subset = value.head(max_rows)
            for _, row in subset.iterrows():
                preview_rows.append(
                    {
                        str(column): _json_safe(row[column])
                        for column in preview_columns
                    }
                )
        return {
            "kind": "dataframe",
            "rows": int(len(getattr(value, "index", []))),
            "columns": [str(column) for column in preview_columns],
            "preview": preview_rows,
        }
    if isinstance(value, dict):
        keys = list(value.keys())[:max_columns]
        return {
            "kind": "dict",
            "keys": [str(key) for key in keys],
            "preview": {str(key): _json_safe(value[key]) for key in keys},
        }
    if isinstance(value, list):
        return {
            "kind": "list",
            "length": len(value),
            "preview": [_json_safe(item) for item in value[:max_rows]],
        }
    return {
        "kind": type(value).__name__,
        "preview": _json_safe(value),
    }


def _probe_call(name: str, fn: Any, **kwargs: Any) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        value = fn(**kwargs)
        return {
            "name": name,
            "ok": True,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "summary": _summarize_value(value),
        }
    except Exception as exc:
        return {
            "name": name,
            "ok": False,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }


def _probe_http_request(
    session: Any,
    method: str,
    name: str,
    url: str,
    timeout_seconds: float,
    params: Optional[Dict[str, Any]] = None,
    data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        request_fn = getattr(session, method.lower())
        response = request_fn(
            url,
            params=params,
            data=data,
            headers=DEFAULT_REQUEST_HEADERS,
            timeout=timeout_seconds,
        )
        result: Dict[str, Any] = {
            "name": name,
            "method": method.upper(),
            "url": url,
            "ok": response.ok,
            "status_code": response.status_code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "content_type": response.headers.get("Content-Type", ""),
        }
        content_type = result["content_type"].lower()
        if "application/json" in content_type:
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    result["json_keys"] = list(payload.keys())[:8]
                    if isinstance(payload.get("result"), dict):
                        result["result_keys"] = list(payload["result"].keys())[:8]
                    if isinstance(payload.get("data"), list):
                        result["data_length"] = len(payload["data"])
                elif isinstance(payload, list):
                    result["json_length"] = len(payload)
            except Exception as exc:
                result["json_parse_error"] = f"{type(exc).__name__}: {exc}"
        else:
            excerpt = response.text[:120].replace("\n", " ").strip()
            if excerpt:
                result["text_excerpt"] = excerpt
        return result
    except Exception as exc:
        return {
            "name": name,
            "method": method.upper(),
            "url": url,
            "ok": False,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }


def run_live_akshare_diagnostics(
    target: str = "600519.SH",
    stock_name: str = "",
    timeout_seconds: float = 12.0,
) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "platform": {
            "python": sys.version.split()[0],
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "dependencies": {
            "pandas": _dependency_snapshot("pandas"),
            "requests": _dependency_snapshot("requests"),
            "bs4": _dependency_snapshot("bs4"),
            "lxml": _dependency_snapshot("lxml"),
        },
        "target": {
            "input_symbol": target,
            "input_stock_name": stock_name,
        },
        "http_probes": [],
        "backend_probes": [],
        "collector_probe": {},
    }

    try:
        backend = DirectAkshareHttpBackend(timeout_seconds=timeout_seconds)
    except Exception as exc:
        report["backend_init"] = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }
        return report

    report["backend_init"] = {
        "ok": True,
        "timeout_seconds": timeout_seconds,
    }
    collector = AkshareCollector(backend=backend, timeout_seconds=timeout_seconds)
    resolved_lookup: Dict[str, Any] = {}

    resolved_symbol = target
    resolved_stock_name = stock_name
    try:
        resolved_target = collector.resolve_target(symbol=target, stock_name=stock_name)
        resolved_symbol = resolved_target["symbol"]
        resolved_stock_name = resolved_target["stock_name"]
        report["target"]["resolved_symbol"] = resolved_symbol
        report["target"]["resolved_stock_name"] = resolved_stock_name
    except Exception as exc:
        report["target"]["resolve_error_type"] = type(exc).__name__
        report["target"]["resolve_error_message"] = str(exc)

    try:
        resolved_lookup = backend.resolve_symbol(resolved_stock_name or target)
        report["target"]["resolved_market_label"] = resolved_lookup.get("market", "")
        report["target"]["resolved_org_id"] = resolved_lookup.get("orgId", "")
    except Exception:
        resolved_lookup = {}

    normalized = None
    try:
        normalized = collector._normalize_symbol(resolved_symbol)
        report["target"]["market"] = normalized.market
        report["target"]["exchange"] = normalized.exchange
        report["target"]["code"] = normalized.code
    except Exception as exc:
        report["target"]["normalize_error_type"] = type(exc).__name__
        report["target"]["normalize_error_message"] = str(exc)

    if normalized is not None:
        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.now() - timedelta(days=30)).strftime("%Y%m%d")

        if normalized.market == "cn":
            market_code = 1 if normalized.code.startswith("6") else 0
            finance_index_url = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index"
            report["http_probes"] = [
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_quote_html",
                    f"https://quote.eastmoney.com/{normalized.tx_code}.html",
                    timeout_seconds=timeout_seconds,
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_kline_api",
                    "https://push2his.eastmoney.com/api/qt/stock/kline/get",
                    timeout_seconds=timeout_seconds,
                    params={
                        "fields1": "f1,f2,f3,f4,f5,f6",
                        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f116",
                        "ut": "7eea3edcaed734bea9cbfc24409ed989",
                        "klt": "101",
                        "fqt": "0",
                        "secid": f"{market_code}.{normalized.code}",
                        "beg": start_date,
                        "end": end_date,
                    },
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_stock_api",
                    "https://push2.eastmoney.com/api/qt/stock/get",
                    timeout_seconds=timeout_seconds,
                    params={
                        "fltt": "2",
                        "invt": "2",
                        "fields": "f57,f58,f116,f43",
                        "secid": f"{market_code}.{normalized.code}",
                    },
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_finance_index_html",
                    finance_index_url,
                    timeout_seconds=timeout_seconds,
                    params={"type": "web", "code": normalized.eastmoney_code.lower()},
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "cninfo_stock_list",
                    "http://www.cninfo.com.cn/new/data/szse_stock.json",
                    timeout_seconds=timeout_seconds,
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "tencent_spot_api",
                    f"https://qt.gtimg.cn/q=s_{normalized.tx_code}",
                    timeout_seconds=timeout_seconds,
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "tencent_kline_api",
                    "https://web.ifzq.gtimg.cn/appstock/app/kline/kline",
                    timeout_seconds=timeout_seconds,
                    params={"param": f"{normalized.tx_code},day,,,30"},
                ),
            ]
            org_id = str(resolved_lookup.get("orgId", "")).strip()
            if org_id:
                report["http_probes"].append(
                    _probe_http_request(
                        backend.session,
                        "post",
                        "cninfo_annual_report_query",
                        "http://www.cninfo.com.cn/new/hisAnnouncement/query",
                        timeout_seconds=timeout_seconds,
                        data={
                            "pageNum": "1",
                            "pageSize": "30",
                            "column": "szse",
                            "tabName": "fulltext",
                            "plate": "",
                            "stock": f"{normalized.code},{org_id}",
                            "searchkey": "",
                            "secid": "",
                            "category": "category_ndbg_szsh",
                            "trade": "",
                            "seDate": f"{datetime.now().year - 2}-01-01~{datetime.now().strftime('%Y-%m-%d')}",
                            "sortName": "",
                            "sortType": "",
                            "isHLtitle": "true",
                        },
                    )
                )
            report["backend_probes"] = [
                _probe_call("resolve_symbol", backend.resolve_symbol, query=resolved_stock_name or target),
                _probe_call("stock_zh_a_hist", backend.stock_zh_a_hist, symbol=normalized.code, period="daily", start_date=start_date, end_date=end_date, adjust=""),
                _probe_call("stock_individual_info_em", backend.stock_individual_info_em, symbol=normalized.code),
                _probe_call("stock_zh_a_spot_tx", backend.stock_zh_a_spot_tx, symbol=normalized.tx_code),
                _probe_call("stock_zh_a_hist_tx", backend.stock_zh_a_hist_tx, symbol=normalized.tx_code, start_date=start_date, end_date=end_date, adjust=""),
                _probe_call("stock_financial_abstract_ths", backend.stock_financial_abstract_ths, symbol=normalized.code, indicator="按年度"),
                _probe_call("eastmoney_company_type", backend._eastmoney_company_type, symbol=normalized.eastmoney_code),
                _probe_call("stock_profit_sheet_by_yearly_em", backend.stock_profit_sheet_by_yearly_em, symbol=normalized.eastmoney_code),
                _probe_call(
                    "stock_financial_analysis_indicator",
                    backend.stock_financial_analysis_indicator,
                    symbol=normalized.code,
                    start_year=str(max(datetime.now().year - 3, 2000)),
                ),
                _probe_call(
                    "stock_zh_a_disclosure_report_cninfo",
                    backend.stock_zh_a_disclosure_report_cninfo,
                    symbol=normalized.code,
                    market="沪深京",
                    category="年报",
                    start_date=f"{datetime.now().year - 2}0101",
                    end_date=end_date,
                ),
            ]
        elif normalized.market == "hk":
            report["http_probes"] = [
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_hk_quote_html",
                    f"https://quote.eastmoney.com/hk/{normalized.code}.html",
                    timeout_seconds=timeout_seconds,
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_hk_kline_api",
                    "https://33.push2his.eastmoney.com/api/qt/stock/kline/get",
                    timeout_seconds=timeout_seconds,
                    params={
                        "secid": f"116.{normalized.code}",
                        "fields1": "f1,f2,f3,f4,f5,f6",
                        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                        "klt": "101",
                        "fqt": "0",
                        "end": "20500000",
                        "lmt": "1000000",
                    },
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "eastmoney_hk_indicator_api",
                    "https://datacenter.eastmoney.com/securities/api/data/v1/get",
                    timeout_seconds=timeout_seconds,
                    params={
                        "reportName": "RPT_CUSTOM_HKF10_FN_MAININDICATORMAX",
                        "columns": "ORG_CODE,SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,TOTAL_MARKET_CAP,OPERATE_INCOME,HOLDER_PROFIT,ROE_AVG,PE_TTM,PB_TTM",
                        "quoteColumns": "",
                        "filter": f'(SECUCODE="{normalized.code}.HK")',
                        "pageNumber": "1",
                        "pageSize": "20",
                        "sortTypes": "-1",
                        "sortColumns": "REPORT_DATE",
                        "source": "F10",
                        "client": "PC",
                        "v": "07945646099062258",
                    },
                ),
                _probe_http_request(
                    backend.session,
                    "get",
                    "cninfo_hk_stock_list",
                    "http://www.cninfo.com.cn/new/data/hke_stock.json",
                    timeout_seconds=timeout_seconds,
                ),
            ]
            report["backend_probes"] = [
                _probe_call("resolve_symbol", backend.resolve_symbol, query=resolved_stock_name or target),
                _probe_call("stock_hk_hist", backend.stock_hk_hist, symbol=normalized.code, period="daily", start_date=start_date, end_date=end_date, adjust=""),
                _probe_call("stock_hk_financial_indicator_em", backend.stock_hk_financial_indicator_em, symbol=normalized.code),
                _probe_call(
                    "stock_financial_hk_analysis_indicator_em",
                    backend.stock_financial_hk_analysis_indicator_em,
                    symbol=normalized.code,
                    indicator="年度",
                ),
                _probe_call(
                    "stock_financial_hk_report_em",
                    backend.stock_financial_hk_report_em,
                    stock=normalized.code,
                    symbol="利润表",
                    indicator="年度",
                ),
            ]

    started = time.perf_counter()
    try:
        payload = collector(target, stock_name)
        entries = payload.get("evidence_entries", [])
        claim_counts: Dict[str, int] = {}
        for entry in entries:
            claim_id = str(entry.get("claim_id", "")).strip()
            if claim_id:
                claim_counts[claim_id] = claim_counts.get(claim_id, 0) + 1
        report["collector_probe"] = {
            "ok": True,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "asset_metadata": payload.get("asset_metadata", {}),
            "entry_count": len(entries),
            "claim_counts": claim_counts,
            "diagnostics_summary": payload.get("collector_diagnostics_summary", {}),
            "diagnostics_preview": (payload.get("collector_diagnostics", []) or [])[:6],
            "source_names": sorted({str(entry.get("source_name", "")) for entry in entries if entry.get("source_name")}),
            "entries_preview": entries[:6],
        }
    except Exception as exc:
        report["collector_probe"] = {
            "ok": False,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }

    report["summary"] = {
        "http_probe_failures": len([item for item in report["http_probes"] if not item.get("ok")]),
        "backend_probe_failures": len([item for item in report["backend_probes"] if not item.get("ok")]),
        "collector_ok": report["collector_probe"].get("ok", False),
        "collector_entry_count": report["collector_probe"].get("entry_count", 0),
        "collector_error_count": ((report["collector_probe"].get("diagnostics_summary", {}) or {}).get("error_count", 0)),
        "collector_fallback_count": ((report["collector_probe"].get("diagnostics_summary", {}) or {}).get("fallback_count", 0)),
    }
    return report


async def run_all_tests():
    print("\n" + "🧪" * 30)
    print("Stock Analysis Council - Skill 2.0 回归测试")
    print("🧪" * 30)

    tests = [
        ("占位URL拒绝", test_fact_packet_rejects_placeholder_url),
        ("核心财务双检与主源门禁", test_core_financial_fact_requires_dual_check_with_primary_source),
        ("上下文按需装配", test_context_assembly_loads_only_active_template),
        ("cninfo与港交所识别主源", test_cninfo_and_hkex_urls_infer_primary),
        ("AkShare CN collector", test_akshare_collector_builds_cn_draft_safe_payload),
        ("A股PE与ROE口径收紧", test_akshare_collector_adds_pe_and_filters_conflicting_roe),
        ("cninfo文本JSON fallback", test_cninfo_disclosure_query_parses_json_with_text_fallback),
        ("AkShare HK collector", test_akshare_collector_builds_hk_draft_safe_payload),
        ("AkShare direct backend injection", test_akshare_collector_accepts_direct_backend_without_python_package),
        ("东方财富阻断时腾讯fallback", test_akshare_collector_falls_back_to_tencent_when_eastmoney_push_is_blocked),
        ("Collector端点失败诊断", test_akshare_collector_exposes_endpoint_diagnostics),
        ("默认Collector自动挂载", test_orchestrator_bootstraps_default_collector_when_host_omits_it),
        ("追加Provider聚合", test_orchestrator_aggregates_extra_evidence_providers),
        ("Override证据导入", test_evidence_override_path_is_loaded_as_provider),
        ("本地解析A股名称", test_orchestrator_resolves_cn_name_before_collection),
        ("本地解析港股名称", test_orchestrator_resolves_hk_name_before_collection),
        ("12席正式发布", test_formal_analysis_requires_12_seats),
        ("席位异常阻断", test_missing_agent_blocks_publication),
        ("重试恢复", test_retry_recovers_transient_failure),
        ("非法Schema阻断", test_invalid_schema_blocks_publication),
        ("原生Fallback Formal", test_native_fallback_stays_grounded),
        ("SeatTask结构化载荷", test_subagent_runner_receives_structured_seat_task),
        ("SynthesisTask结构化载荷", test_harness_synthesizer_receives_structured_synthesis_task),
        ("Draft稳定输出", test_draft_fallback_keeps_12_seats_active),
        ("银行模板门禁", test_bank_template_missing_packet_stays_draft),
        ("互联网平台双源核心门禁", test_platform_dual_checked_core_packet_can_publish_formal_with_quality_gaps),
        ("Markdown可追溯且Draft安全", test_feishu_generator_keeps_claim_traceability_and_draft_safety),
        ("Draft研究评分诊断输出", test_draft_report_includes_research_score_confidence_and_data_gaps),
        ("平台默认输出", test_run_council_platform_defaults_choose_document_output),
        ("Markdown文档输出", test_markdown_doc_output_writes_local_report),
        ("Feishu直接发布", test_feishu_doc_publisher_sends_without_local_report_when_successful),
        ("Feishu发布失败本地兜底", test_feishu_doc_publisher_failure_falls_back_to_local_report),
        ("Batch过滤非Formal", test_batch_processor_filters_non_formal_reports),
        ("席位超时阻断", test_agent_timeout_enters_blocked_instead_of_hanging),
        ("同步Collector超时", test_sync_collector_timeout_is_enforced),
        ("blocked诊断输出", test_blocked_report_exposes_fact_gate_diagnostics),
        ("进度回调活性事件", test_progress_callback_receives_liveness_events),
        ("聊天进度桥节流", test_chat_progress_bridge_throttles_heartbeats_for_hosted_chat),
        ("进度文本渲染", test_render_progress_markdown_includes_stage_and_counts),
        ("进度文本blocked诊断", test_render_progress_markdown_includes_blocked_diagnostics),
        ("进度文本draft诊断", test_render_progress_markdown_includes_draft_diagnostics),
        ("max_time总兜底", test_max_time_guard_blocks_run_level_deadlock),
        ("日志写盘与压缩", test_logs_are_written_and_old_logs_are_compressed),
        ("日志包含collector错误", test_logs_include_collector_endpoint_errors),
    ]

    results = []
    for name, test_func in tests:
        try:
            passed = await test_func()
        except Exception as exc:
            print(f"❌ {name} 失败: {exc}")
            import traceback
            traceback.print_exc()
            passed = False
        results.append((name, passed))

    print("\n" + "=" * 60)
    print("📊 测试结果汇总")
    print("=" * 60)
    passed_count = 0
    for name, passed in results:
        status = "✅ 通过" if passed else "❌ 失败"
        print(f"   {status} - {name}")
        if passed:
            passed_count += 1

    total = len(results)
    print(f"\n总计: {passed_count}/{total} 通过 ({(passed_count / total) * 100:.1f}%)")
    return passed_count == total


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stock Analysis Council regression and live collector diagnostics.")
    parser.add_argument(
        "--live-akshare",
        action="store_true",
        help="Probe the bundled direct AkShare-compatible backend against live public endpoints.",
    )
    parser.add_argument(
        "--target",
        default="600519.SH",
        help="Security code or company name used by --live-akshare.",
    )
    parser.add_argument(
        "--stock-name",
        default="",
        help="Optional display name used by --live-akshare.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=12.0,
        help="Per-request timeout in seconds used by --live-akshare.",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output for --live-akshare.",
    )
    return parser


def main() -> int:
    args = _build_cli_parser().parse_args()
    if args.live_akshare:
        payload = run_live_akshare_diagnostics(
            target=args.target,
            stock_name=args.stock_name,
            timeout_seconds=args.timeout,
        )
        indent = 2 if args.pretty else None
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")
        return 0
    success = asyncio.run(run_all_tests())
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
