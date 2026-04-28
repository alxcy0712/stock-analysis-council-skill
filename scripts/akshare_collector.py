#!/usr/bin/env python3
"""
AkShare-backed structured collector for Stock Analysis Council.

This collector is designed for the first stage of the council workflow:
discover -> fetch -> normalize -> reconcile -> freeze_fact_packet

It prefers structured market/financial endpoints over generic web search so the
host can still build a draft-safe fact packet when browser search is degraded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from io import StringIO
import json
import math
import re
from typing import Any, Callable, Dict, List, Optional

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - optional at runtime
    BeautifulSoup = None

try:
    import pandas as pd
except ImportError:  # pragma: no cover - optional at runtime
    pd = None

try:
    import requests
except ImportError:  # pragma: no cover - optional at runtime
    requests = None


CNINFO_DISCLOSURE_URL = (
    "http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search"
)
DEFAULT_REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://quote.eastmoney.com/",
}
CNINFO_COLUMN_MAP = {
    "沪深京": "szse",
    "港股": "hke",
    "三板": "third",
    "基金": "fund",
    "债券": "bond",
    "监管": "regulator",
    "预披露": "pre_disclosure",
}
CNINFO_CATEGORY_MAP = {
    "年报": "category_ndbg_szsh",
    "半年报": "category_bndbg_szsh",
    "一季报": "category_yjdbg_szsh",
    "三季报": "category_sjdbg_szsh",
    "业绩预告": "category_yjygjxz_szsh",
    "权益分派": "category_qyfpxzcs_szsh",
    "董事会": "category_dshgg_szsh",
    "监事会": "category_jshgg_szsh",
    "股东大会": "category_gddh_szsh",
    "日常经营": "category_rcjy_szsh",
    "公司治理": "category_gszl_szsh",
    "中介报告": "category_zj_szsh",
    "首发": "category_sf_szsh",
    "增发": "category_zf_szsh",
    "股权激励": "category_gqjl_szsh",
    "配股": "category_pg_szsh",
    "解禁": "category_jj_szsh",
    "公司债": "category_gszq_szsh",
    "可转债": "category_kzzq_szsh",
    "其他融资": "category_qtrz_szsh",
    "股权变动": "category_gqbd_szsh",
    "补充更正": "category_bcgz_szsh",
    "澄清致歉": "category_cqdq_szsh",
    "风险提示": "category_fxts_szsh",
    "特别处理和退市": "category_tbclts_szsh",
    "退市整理期": "category_tszlq_szsh",
}
CNINFO_STOCK_DATA_URLS = {
    "沪深京": "http://www.cninfo.com.cn/new/data/szse_stock.json",
    "港股": "http://www.cninfo.com.cn/new/data/hke_stock.json",
    "三板": "http://www.cninfo.com.cn/new/data/gfzr_stock.json",
    "基金": "http://www.cninfo.com.cn/new/data/fund_stock.json",
    "债券": "http://www.cninfo.com.cn/new/data/bond_stock.json",
}


@dataclass(frozen=True)
class NormalizedSymbol:
    raw_symbol: str
    market: str
    code: str
    exchange: str

    @property
    def canonical(self) -> str:
        return f"{self.code}.{self.exchange}"

    @property
    def eastmoney_code(self) -> str:
        return f"{self.exchange}{self.code}"

    @property
    def tx_code(self) -> str:
        return f"{self.exchange.lower()}{self.code}"


class DirectAkshareHttpBackend:
    """Minimal AkShare-compatible backend that talks to public HTTP endpoints directly."""

    def __init__(
        self,
        session: Any = None,
        timeout_seconds: float = 15.0,
    ):
        if requests is None or pd is None:
            raise RuntimeError("Direct AkShare HTTP backend requires requests and pandas")
        self.session = session if session is not None else requests.Session()
        self.timeout_seconds = max(3.0, float(timeout_seconds))
        headers = getattr(self.session, "headers", None)
        if isinstance(headers, dict):
            headers.update(DEFAULT_REQUEST_HEADERS)
        self._cninfo_stock_cache: Dict[str, Dict[str, str]] = {}
        self._cninfo_stock_rows_cache: Dict[str, List[Dict[str, str]]] = {}

    def stock_zh_a_hist(
        self,
        symbol: str,
        period: str = "daily",
        start_date: str = "19700101",
        end_date: str = "20500101",
        adjust: str = "",
    ) -> Any:
        market_code = 1 if symbol.startswith("6") else 0
        adjust_map = {"qfq": "1", "hfq": "2", "": "0"}
        period_map = {"daily": "101", "weekly": "102", "monthly": "103"}
        params = {
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f116",
            "ut": "7eea3edcaed734bea9cbfc24409ed989",
            "klt": period_map.get(period, "101"),
            "fqt": adjust_map.get(adjust, "0"),
            "secid": f"{market_code}.{symbol}",
            "beg": start_date,
            "end": end_date,
        }
        data_json = self._get_json("https://push2his.eastmoney.com/api/qt/stock/kline/get", params=params)
        klines = (((data_json or {}).get("data") or {}).get("klines")) or []
        if not klines:
            return pd.DataFrame()
        frame = pd.DataFrame([item.split(",") for item in klines])
        frame["股票代码"] = symbol
        frame.columns = [
            "日期",
            "开盘",
            "收盘",
            "最高",
            "最低",
            "成交量",
            "成交额",
            "振幅",
            "涨跌幅",
            "涨跌额",
            "换手率",
            "股票代码",
        ]
        return self._coerce_frame_numbers(frame, ["开盘", "收盘", "最高", "最低", "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率"], date_columns=["日期"])

    def stock_zh_a_hist_tx(
        self,
        symbol: str,
        start_date: str = "19700101",
        end_date: str = "20500101",
        adjust: str = "",
    ) -> Any:
        normalized_symbol = self._tx_symbol(symbol)
        if adjust in {"qfq", "hfq"}:
            url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
            params = {"param": f"{normalized_symbol},day,,,{self._tx_kline_limit(start_date, end_date)},{adjust}"}
            data_json = self._get_json(url, params=params, headers=self._tx_headers())
            rows = (((data_json or {}).get("data") or {}).get(normalized_symbol) or {}).get(f"{adjust}day") or []
        else:
            url = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
            params = {"param": f"{normalized_symbol},day,,,{self._tx_kline_limit(start_date, end_date)}"}
            data_json = self._get_json(url, params=params, headers=self._tx_headers())
            rows = (((data_json or {}).get("data") or {}).get(normalized_symbol) or {}).get("day") or []
        if not rows:
            return pd.DataFrame()
        frame = pd.DataFrame(rows, columns=["date", "open", "close", "high", "low", "volume"])
        frame = self._coerce_frame_numbers(frame, ["open", "close", "high", "low", "volume"], date_columns=["date"])
        if "date" in frame.columns:
            frame = frame[(frame["date"] >= self._date_as_date(start_date)) & (frame["date"] <= self._date_as_date(end_date))]
        return frame.reset_index(drop=True)

    def stock_zh_a_spot_tx(self, symbol: str) -> Any:
        normalized_symbol = self._tx_symbol(symbol)
        response = self.session.get(
            "https://qt.gtimg.cn/q=s_" + normalized_symbol,
            headers=self._tx_headers(),
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        payload = response.text.strip()
        values = self._tx_payload_values(payload)
        if len(values) < 10:
            return pd.DataFrame()
        latest = self._numeric_value(values[3])
        market_cap_yi = self._numeric_value(values[9])
        rows = [
            {"item": "股票简称", "value": values[1]},
            {"item": "股票代码", "value": values[2]},
        ]
        if latest is not None:
            rows.append({"item": "最新", "value": latest})
        if market_cap_yi is not None:
            rows.append({"item": "总市值", "value": market_cap_yi * 1e8})
        return pd.DataFrame(rows)

    def stock_individual_info_em(self, symbol: str) -> Any:
        market_code = 1 if symbol.startswith("6") else 0
        params = {
            "fltt": "2",
            "invt": "2",
            "fields": (
                "f120,f121,f122,f174,f175,f59,f163,f43,f57,f58,f169,f170,f46,f44,f51,f168,"
                "f47,f164,f116,f60,f45,f52,f50,f48,f167,f117,f71,f161,f49,f530,f135,f136,"
                "f137,f138,f139,f141,f142,f144,f145,f147,f148,f140,f143,f146,f149,f55,f62,"
                "f162,f92,f173,f104,f105,f84,f85,f183,f184,f185,f186,f187,f188,f189,f190,"
                "f191,f192,f107,f111,f86,f177,f78,f110,f262,f263,f264,f267,f268,f255,f256,"
                "f257,f258,f127,f199,f128,f198,f259,f260,f261,f171,f277,f278,f279,f288,f152,"
                "f250,f251,f252,f253,f254,f269,f270,f271,f272,f273,f274,f275,f276,f265,f266,"
                "f289,f290,f286,f285,f292,f293,f294,f295,f43"
            ),
            "secid": f"{market_code}.{symbol}",
        }
        data_json = self._get_json("https://push2.eastmoney.com/api/qt/stock/get", params=params)
        frame = pd.DataFrame(data_json).reset_index()
        for column in ("rc", "rt", "svr", "lt", "full"):
            if column in frame.columns:
                del frame[column]
        code_name_map = {
            "f57": "股票代码",
            "f58": "股票简称",
            "f84": "总股本",
            "f85": "流通股",
            "f127": "行业",
            "f116": "总市值",
            "f117": "流通市值",
            "f189": "上市时间",
            "f43": "最新",
        }
        frame["index"] = frame["index"].map(code_name_map)
        frame = frame[pd.notna(frame["index"])]
        if "dlmkts" in frame.columns:
            del frame["dlmkts"]
        frame.columns = ["item", "value"]
        return frame.reset_index(drop=True)

    def stock_financial_abstract_ths(self, symbol: str, indicator: str = "按报告期") -> Any:
        if BeautifulSoup is None:
            return pd.DataFrame()
        url = f"https://basic.10jqka.com.cn/new/{symbol}/finance.html"
        response = self.session.get(url, headers=DEFAULT_REQUEST_HEADERS, timeout=self.timeout_seconds)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, features="lxml")
        payload_tag = soup.find(name="p", attrs={"id": "main"})
        if payload_tag is None or not payload_tag.string:
            return pd.DataFrame()
        data_json = json.loads(payload_tag.string)
        index_columns = [item[0] if isinstance(item, list) else item for item in data_json["title"]]
        if indicator == "按报告期":
            frame = pd.DataFrame(data_json["report"][1:], columns=data_json["report"][0], index=index_columns[1:])
        elif indicator == "按单季度":
            frame = pd.DataFrame(data_json["simple"][1:], columns=data_json["simple"][0], index=index_columns[1:])
        else:
            frame = pd.DataFrame(data_json["year"][1:], columns=data_json["year"][0], index=index_columns[1:])
        frame = frame.T.reset_index().rename(columns={"index": "报告期"})
        return frame.sort_values(by="报告期", ignore_index=True)

    def stock_profit_sheet_by_yearly_em(self, symbol: str) -> Any:
        company_type = self._eastmoney_company_type(symbol)
        if not company_type:
            return pd.DataFrame()
        params = {
            "companyType": company_type,
            "reportDateType": "1",
            "code": symbol,
        }
        data_json = self._get_json(
            "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/lrbDateAjaxNew",
            params=params,
        )
        reports = (data_json or {}).get("data") or []
        if not reports:
            return pd.DataFrame()
        date_frame = pd.DataFrame(reports)
        if date_frame.empty or "REPORT_DATE" not in date_frame.columns:
            return pd.DataFrame()
        report_dates = [
            self._date_text(value)
            for value in date_frame["REPORT_DATE"].tolist()
            if self._date_text(value)
        ]
        frames: List[Any] = []
        for offset in range(0, len(report_dates), 5):
            date_chunk = ",".join(report_dates[offset : offset + 5])
            if not date_chunk:
                continue
            detail_json = self._get_json(
                "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/lrbAjaxNew",
                params={
                    "companyType": company_type,
                    "reportDateType": "1",
                    "reportType": "1",
                    "dates": date_chunk,
                    "code": symbol,
                },
            )
            rows = (detail_json or {}).get("data") or []
            if rows:
                frames.append(pd.DataFrame(rows))
        frames = [
            frame.dropna(axis=1, how="all")
            for frame in frames
            if frame is not None and not frame.empty
        ]
        if not frames:
            return pd.DataFrame()
        combined = pd.concat(frames, ignore_index=True)
        if "REPORT_DATE" in combined.columns:
            combined["REPORT_DATE"] = combined["REPORT_DATE"].apply(self._date_text)
        if "NOTICE_DATE" in combined.columns:
            combined["NOTICE_DATE"] = combined["NOTICE_DATE"].apply(self._date_text)
        return combined

    def stock_financial_analysis_indicator(self, symbol: str, start_year: str = "1900") -> Any:
        if BeautifulSoup is None:
            return pd.DataFrame()
        root_url = (
            f"https://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/"
            f"stockid/{symbol}/ctrl/2020/displaytype/4.phtml"
        )
        response = self.session.get(root_url, headers=DEFAULT_REQUEST_HEADERS, timeout=self.timeout_seconds)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, features="lxml")
        root_node = soup.find(attrs={"id": "con02-1"})
        if root_node is None:
            return pd.DataFrame()
        table = root_node.find("table")
        if table is None:
            return pd.DataFrame()
        year_list = [item.text.strip() for item in table.find_all("a") if item.text.strip()]
        if not year_list:
            return pd.DataFrame()
        if start_year in year_list:
            year_list = year_list[: year_list.index(start_year) + 1]
        frames: List[Any] = []
        for year_item in year_list:
            url = (
                f"https://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/"
                f"stockid/{symbol}/ctrl/{year_item}/displaytype/4.phtml"
            )
            html = self.session.get(url, headers=DEFAULT_REQUEST_HEADERS, timeout=self.timeout_seconds).text
            tables = pd.read_html(StringIO(html))
            if len(tables) <= 12:
                continue
            temp_df = tables[12].iloc[:, :-1]
            temp_df.columns = temp_df.iloc[0, :]
            temp_df = temp_df.iloc[1:, :]
            indicator_sections = [
                "每股指标",
                "盈利能力",
                "成长能力",
                "营运能力",
                "偿债及资本结构",
                "现金流量",
                "其他指标",
            ]
            big_df = pd.DataFrame()
            for index, indicator_name in enumerate(indicator_sections):
                start_idx = temp_df.loc[temp_df.iloc[:, 0].astype(str).str.find(indicator_name) == 0, :].index
                if len(start_idx) == 0:
                    continue
                if index == len(indicator_sections) - 1:
                    inner_df = temp_df[start_idx[0] :].T
                else:
                    end_idx = temp_df.loc[
                        temp_df.iloc[:, 0].astype(str).str.find(indicator_sections[index + 1]) == 0,
                        :,
                    ].index
                    if len(end_idx) == 0:
                        inner_df = temp_df[start_idx[0] :].T
                    else:
                        inner_df = temp_df[start_idx[0] : end_idx[0] - 1].T
                inner_df = inner_df.reset_index(drop=True)
                big_df = pd.concat([big_df, inner_df], axis=1)
            if big_df.empty:
                continue
            big_df.columns = big_df.iloc[0, :].tolist()
            big_df = big_df.iloc[1:, :]
            big_df.index = temp_df.columns.tolist()[1:]
            frames.append(big_df)
        if not frames:
            return pd.DataFrame()
        out_df = pd.concat(frames).dropna().reset_index().rename(columns={"index": "日期"})
        out_df["日期"] = pd.to_datetime(out_df["日期"], errors="coerce").dt.date
        for column in out_df.columns[1:]:
            out_df[column] = pd.to_numeric(out_df[column], errors="coerce")
        return out_df.sort_values(by=["日期"], ignore_index=True)

    def stock_zh_a_disclosure_report_cninfo(
        self,
        symbol: str,
        market: str = "沪深京",
        keyword: str = "",
        category: str = "",
        start_date: str = "20230618",
        end_date: str = "20231219",
    ) -> Any:
        stock_id_map = self._cninfo_stock_map(market)
        org_id = stock_id_map.get(symbol)
        if not org_id:
            return pd.DataFrame(columns=["代码", "简称", "公告标题", "公告时间", "公告链接"])
        payload = {
            "pageNum": "1",
            "pageSize": "30",
            "column": CNINFO_COLUMN_MAP.get(market, "szse"),
            "tabName": "fulltext",
            "plate": "",
            "stock": f"{symbol},{org_id}",
            "searchkey": keyword,
            "secid": "",
            "category": CNINFO_CATEGORY_MAP.get(category, ""),
            "trade": "",
            "seDate": f"{self._date_dash(start_date)}~{self._date_dash(end_date)}",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "true",
        }
        response = self.session.post(
            "http://www.cninfo.com.cn/new/hisAnnouncement/query",
            data=payload,
            headers={
                **DEFAULT_REQUEST_HEADERS,
                "Referer": "http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
                "Origin": "http://www.cninfo.com.cn",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        if not response.text.strip():
            return pd.DataFrame(columns=["代码", "简称", "公告标题", "公告时间", "公告链接"])
        text_json = self._response_json(response)
        announcements = text_json.get("announcements") or []
        if not announcements:
            return pd.DataFrame(columns=["代码", "简称", "公告标题", "公告时间", "公告链接"])
        frame = pd.DataFrame(announcements)
        frame.rename(
            columns={
                "secCode": "代码",
                "secName": "简称",
                "announcementTitle": "公告标题",
                "announcementTime": "公告时间",
            },
            inplace=True,
        )
        frame = frame[["代码", "简称", "公告标题", "公告时间", "announcementId", "orgId"]]
        frame["公告时间"] = pd.to_datetime(frame["公告时间"], unit="ms", utc=True, errors="coerce")
        frame["公告时间"] = frame["公告时间"].dt.tz_convert("Asia/Shanghai").dt.tz_localize(None).astype(str)
        frame["公告链接"] = [
            (
                f"http://www.cninfo.com.cn/new/disclosure/detail?stockCode={code}"
                f"&announcementId={announcement_id}&orgId={org_id}&announcementTime={announce_time}"
            )
            for code, announcement_id, org_id, announce_time in zip(
                frame["代码"],
                frame["announcementId"],
                frame["orgId"],
                frame["公告时间"],
            )
        ]
        return frame[["代码", "简称", "公告标题", "公告时间", "公告链接"]]

    def stock_hk_hist(
        self,
        symbol: str,
        period: str = "daily",
        start_date: str = "19700101",
        end_date: str = "22220101",
        adjust: str = "",
    ) -> Any:
        adjust_map = {"qfq": "1", "hfq": "2", "": "0"}
        period_map = {"daily": "101", "weekly": "102", "monthly": "103"}
        params = {
            "secid": f"116.{symbol}",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": period_map.get(period, "101"),
            "fqt": adjust_map.get(adjust, "0"),
            "end": "20500000",
            "lmt": "1000000",
        }
        data_json = self._get_json("https://33.push2his.eastmoney.com/api/qt/stock/kline/get", params=params)
        klines = (((data_json or {}).get("data") or {}).get("klines")) or []
        if not klines:
            return pd.DataFrame()
        frame = pd.DataFrame([item.split(",") for item in klines])
        frame.columns = [
            "日期",
            "开盘",
            "收盘",
            "最高",
            "最低",
            "成交量",
            "成交额",
            "振幅",
            "涨跌幅",
            "涨跌额",
            "换手率",
        ]
        frame = self._coerce_frame_numbers(frame, ["开盘", "收盘", "最高", "最低", "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率"], date_columns=["日期"])
        frame.index = pd.to_datetime(frame["日期"], errors="coerce")
        frame = frame[start_date:end_date]
        return frame.reset_index(drop=True)

    def stock_hk_financial_indicator_em(self, symbol: str) -> Any:
        params = {
            "reportName": "RPT_CUSTOM_HKF10_FN_MAININDICATORMAX",
            "columns": (
                "ORG_CODE,SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,SECURITY_INNER_CODE,REPORT_DATE,"
                "BASIC_EPS,PER_NETCASH_OPERATE,BPS,BPS_NEDILUTED,COMMON_ACS,PER_SHARES,"
                "ISSUED_COMMON_SHARES,HK_COMMON_SHARES,TOTAL_MARKET_CAP,HKSK_MARKET_CAP,"
                "OPERATE_INCOME,OPERATE_INCOME_SQ,OPERATE_INCOME_QOQ,OPERATE_INCOME_QOQ_SQ,"
                "HOLDER_PROFIT,HOLDER_PROFIT_SQ,HOLDER_PROFIT_QOQ,HOLDER_PROFIT_QOQ_SQ,PE_TTM,"
                "PE_TTM_SQ,PB_TTM,PB_TTM_SQ,NET_PROFIT_RATIO,NET_PROFIT_RATIO_SQ,ROE_AVG,"
                "ROE_AVG_SQ,ROA,ROA_SQ,DIVIDEND_TTM,DIVIDEND_LFY,DIVI_RATIO,DIVIDEND_RATE,"
                "IS_CNY_CODE"
            ),
            "quoteColumns": "",
            "filter": f'(SECUCODE="{symbol}.HK")',
            "pageNumber": "1",
            "pageSize": "200",
            "sortTypes": "-1",
            "sortColumns": "REPORT_DATE",
            "source": "F10",
            "client": "PC",
            "v": "07945646099062258",
        }
        data_json = self._get_json("https://datacenter.eastmoney.com/securities/api/data/v1/get", params=params)
        rows = (((data_json or {}).get("result")) or {}).get("data") or []
        if not rows:
            return pd.DataFrame()
        frame = pd.DataFrame(rows)
        field_mapping = {
            "TOTAL_MARKET_CAP": "总市值(港元)",
            "OPERATE_INCOME": "营业总收入",
            "HOLDER_PROFIT": "净利润",
            "ROE_AVG": "股东权益回报率(%)",
            "PE_TTM": "市盈率",
            "PB_TTM": "市净率",
        }
        frame.rename(columns=field_mapping, inplace=True)
        return frame[[column for column in field_mapping.values() if column in frame.columns]]

    def stock_financial_hk_analysis_indicator_em(self, symbol: str, indicator: str = "年度") -> Any:
        params = {
            "reportName": "RPT_HKF10_FN_MAININDICATOR",
            "columns": "HKF10_FN_MAININDICATOR",
            "quoteColumns": "",
            "pageNumber": "1",
            "pageSize": "9",
            "sortTypes": "-1",
            "sortColumns": "STD_REPORT_DATE",
            "source": "F10",
            "client": "PC",
            "v": "01975982096513973",
        }
        if indicator == "年度":
            params["filter"] = f'(SECUCODE="{symbol}.HK")(DATE_TYPE_CODE="001")'
        else:
            params["filter"] = f'(SECUCODE="{symbol}.HK")'
        data_json = self._get_json("https://datacenter.eastmoney.com/securities/api/data/v1/get", params=params)
        rows = (((data_json or {}).get("result")) or {}).get("data") or []
        return pd.DataFrame(rows)

    def stock_financial_hk_report_em(
        self,
        stock: str,
        symbol: str = "利润表",
        indicator: str = "年度",
    ) -> Any:
        params = {
            "reportName": "RPT_CUSTOM_HKSK_APPFN_CASHFLOW_SUMMARY",
            "columns": (
                "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,START_DATE,REPORT_DATE,"
                "FISCAL_YEAR,CURRENCY,ACCOUNT_STANDARD,REPORT_TYPE"
            ),
            "quoteColumns": "",
            "filter": f'(SECUCODE="{stock}.HK")',
            "source": "F10",
            "client": "PC",
            "v": "02092616586970355",
        }
        data_json = self._get_json("https://datacenter.eastmoney.com/securities/api/data/v1/get", params=params)
        result_rows = (((data_json or {}).get("result")) or {}).get("data") or []
        if not result_rows:
            return pd.DataFrame()
        report_list = (result_rows[0] or {}).get("REPORT_LIST") or []
        frame = pd.DataFrame(report_list)
        if frame.empty or "REPORT_DATE" not in frame.columns:
            return pd.DataFrame()
        if indicator == "年度" and "REPORT_TYPE" in frame.columns:
            frame = frame[frame["REPORT_TYPE"] == "年报"]
        frame["REPORT_DATE"] = frame["REPORT_DATE"].apply(self._date_text)
        return frame.reset_index(drop=True)

    def _get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        request_headers = headers or DEFAULT_REQUEST_HEADERS
        response = self.session.get(url, params=params, headers=request_headers, timeout=self.timeout_seconds)
        response.raise_for_status()
        return self._response_json(response)

    def _response_json(self, response: Any) -> Dict[str, Any]:
        try:
            return response.json()
        except Exception:
            text = str(getattr(response, "text", "") or "").strip().lstrip("\ufeff")
            if not text:
                return {}
            for start_char, end_char in (("{", "}"), ("[", "]")):
                start_index = text.find(start_char)
                end_index = text.rfind(end_char)
                if start_index >= 0 and end_index >= start_index:
                    candidate = text[start_index : end_index + 1]
                    try:
                        return json.loads(candidate)
                    except Exception:
                        continue
            return json.loads(text)

    def _coerce_frame_numbers(
        self,
        frame: Any,
        number_columns: List[str],
        date_columns: Optional[List[str]] = None,
    ) -> Any:
        for column in date_columns or []:
            if column in frame.columns:
                frame[column] = pd.to_datetime(frame[column], errors="coerce").dt.date
        for column in number_columns:
            if column in frame.columns:
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
        return frame

    def _eastmoney_company_type(self, symbol: str) -> str:
        if BeautifulSoup is None:
            return ""
        response = self.session.get(
            "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index",
            params={"type": "web", "code": symbol.lower()},
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, features="lxml")
        hidden = soup.find(attrs={"id": "hidctype"})
        return hidden.get("value", "") if hidden else ""

    def _cninfo_stock_map(self, market: str) -> Dict[str, str]:
        if market in self._cninfo_stock_cache:
            return self._cninfo_stock_cache[market]
        rows = self._cninfo_stock_rows(market)
        mapping = {row.get("code", ""): row.get("orgId", "") for row in rows if row.get("code")}
        self._cninfo_stock_cache[market] = mapping
        return mapping

    def _cninfo_stock_rows(self, market: str) -> List[Dict[str, str]]:
        if market in self._cninfo_stock_rows_cache:
            return self._cninfo_stock_rows_cache[market]
        url = CNINFO_STOCK_DATA_URLS.get(market)
        if not url:
            return []
        data_json = self._get_json(url)
        stock_list = data_json.get("stockList") or []
        rows = [
            {
                "code": str(item.get("code", "")).strip(),
                "name": str(item.get("zwjc", "")).strip(),
                "pinyin": str(item.get("pinyin", "")).strip().lower(),
                "orgId": str(item.get("orgId", "")).strip(),
                "market": market,
            }
            for item in stock_list
            if item.get("code")
        ]
        self._cninfo_stock_rows_cache[market] = rows
        return rows

    def resolve_symbol(self, query: str) -> Dict[str, str]:
        needle = self._normalize_lookup_text(query)
        if not needle:
            raise ValueError("empty target")

        exact_matches: List[Dict[str, str]] = []
        prefix_matches: List[Dict[str, str]] = []
        fuzzy_matches: List[Dict[str, str]] = []
        for market in ("沪深京", "港股"):
            for row in self._cninfo_stock_rows(market):
                code = row.get("code", "")
                code_trimmed = code.lstrip("0") or "0"
                name = self._normalize_lookup_text(row.get("name", ""))
                pinyin = self._normalize_lookup_text(row.get("pinyin", ""))
                if needle in {self._normalize_lookup_text(code), self._normalize_lookup_text(code_trimmed), name, pinyin}:
                    exact_matches.append(row)
                elif name.startswith(needle) or pinyin.startswith(needle):
                    prefix_matches.append(row)
                elif needle in name or needle in pinyin:
                    fuzzy_matches.append(row)

        matches = exact_matches or prefix_matches or fuzzy_matches
        if not matches:
            raise ValueError(f"unable to resolve target: {query}")
        if len(matches) > 1:
            preview = ", ".join(
                f"{item.get('name', item.get('code', ''))}({item.get('code', '')})"
                for item in matches[:5]
            )
            raise ValueError(f"ambiguous target: {query}; candidates: {preview}")
        return matches[0]

    def lookup_symbol_name(self, market: str, code: str) -> str:
        normalized_code = str(code).strip()
        for row in self._cninfo_stock_rows(market):
            if row.get("code") == normalized_code:
                return row.get("name", "")
        return ""

    def _normalize_lookup_text(self, value: Any) -> str:
        return re.sub(r"\s+", "", str(value or "").strip()).lower()

    def _tx_headers(self) -> Dict[str, str]:
        return {
            **DEFAULT_REQUEST_HEADERS,
            "Referer": "https://gu.qq.com/",
        }

    def _tx_symbol(self, symbol: str) -> str:
        candidate = str(symbol or "").strip().lower()
        if candidate.startswith(("sh", "sz", "bj")):
            return candidate
        digits = re.sub(r"\D", "", candidate)
        if len(digits) != 6:
            raise ValueError(f"Unsupported Tencent symbol format: {symbol}")
        prefix = "sh" if digits.startswith(("5", "6", "9")) else "sz"
        if digits.startswith(("4", "8")):
            prefix = "bj"
        return prefix + digits

    def _tx_kline_limit(self, start_date: str, end_date: str) -> int:
        start = self._date_as_date(start_date)
        end = self._date_as_date(end_date)
        if start is None or end is None:
            return 60
        delta_days = max((end - start).days + 5, 10)
        return min(max(delta_days, 30), 320)

    def _tx_payload_values(self, payload: str) -> List[str]:
        if not payload or "=" not in payload:
            return []
        _, _, raw = payload.partition("=")
        raw = raw.strip().strip(";").strip().strip('"')
        return [item.strip() for item in raw.split("~")]

    def _date_dash(self, value: str) -> str:
        if len(value) == 8 and value.isdigit():
            return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
        return value

    def _date_as_date(self, value: Any) -> Any:
        text = self._date_text(value)
        if not text:
            return None
        try:
            return pd.to_datetime(text, errors="coerce").date()
        except Exception:
            return None

    def _numeric_value(self, value: Any) -> Optional[float]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            if isinstance(value, float) and math.isnan(value):
                return None
            return float(value)
        text = str(value).strip().replace(",", "")
        if not text or text.lower() in {"none", "nan", "false", "--"}:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        return float(match.group(0))

    def _date_text(self, value: Any) -> str:
        if value is None:
            return ""
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        match = re.search(r"\d{4}-\d{2}-\d{2}", text)
        if match:
            return match.group(0)
        match = re.search(r"\d{8}", text)
        if match:
            raw = match.group(0)
            return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        return text


class AkshareCollector:
    """Build evidence rows from AkShare-compatible direct endpoints for CN and HK equities."""

    def __init__(
        self,
        ak_module: Any = None,
        backend: Any = None,
        now_func: Optional[Callable[[], datetime]] = None,
        history_window_days: int = 30,
        timeout_seconds: float = 15.0,
        logger: Optional[Any] = None,
        max_diagnostics: int = 100,
    ):
        self.ak = backend if backend is not None else (ak_module if ak_module is not None else DirectAkshareHttpBackend(timeout_seconds=timeout_seconds))
        self.now_func = now_func or datetime.now
        self.history_window_days = max(5, int(history_window_days))
        self.timeout_seconds = max(3.0, float(timeout_seconds))
        self.logger = logger
        self.max_diagnostics = max(10, int(max_diagnostics))
        self.last_diagnostics: List[Dict[str, Any]] = []
        self.last_diagnostics_summary: Dict[str, Any] = {}

    def __call__(self, symbol: str, stock_name: str = "") -> Dict[str, Any]:
        self.last_diagnostics = []
        self.last_diagnostics_summary = {}
        try:
            resolved_target = self.resolve_target(symbol=symbol, stock_name=stock_name)
            normalized = self._normalize_symbol(resolved_target["symbol"])
            resolved_name = resolved_target["stock_name"] or stock_name or normalized.code
            if normalized.market == "cn":
                payload = self._collect_cn_equity(normalized, resolved_name)
            elif normalized.market == "hk":
                payload = self._collect_hk_equity(normalized, resolved_name)
            else:
                raise ValueError(f"Unsupported symbol format for AkShare collector: {symbol}")
        except Exception as exc:
            self._record_diagnostic(
                level="error",
                stage="collector_run_failed",
                message="collector run failed before payload assembly",
                symbol=symbol,
                stock_name=stock_name,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            self.last_diagnostics_summary = self._build_diagnostics_summary()
            raise
        return self._finalize_payload(payload)

    def resolve_target(self, symbol: str, stock_name: str = "") -> Dict[str, str]:
        try:
            normalized = self._normalize_symbol(symbol)
            resolved_name = stock_name or self._lookup_stock_name(normalized) or normalized.code
            return {"symbol": normalized.canonical, "stock_name": resolved_name}
        except ValueError:
            pass

        query = stock_name or symbol
        resolver = getattr(self.ak, "resolve_symbol", None)
        if not callable(resolver):
            raise ValueError(f"Unsupported symbol format for AkShare collector: {symbol}")

        resolved = resolver(query)
        market = str((resolved or {}).get("market", "")).strip()
        code = str((resolved or {}).get("code", "")).strip()
        resolved_name = str((resolved or {}).get("name", "")).strip() or stock_name or symbol
        if market == "港股":
            canonical = f"{code.zfill(5)}.HK"
        elif market == "沪深京":
            canonical = self._normalize_symbol(code).canonical
        else:
            canonical = self._normalize_symbol(code).canonical
        return {"symbol": canonical, "stock_name": resolved_name}

    def _collect_cn_equity(self, normalized: NormalizedSymbol, stock_name: str) -> Dict[str, Any]:
        evidence_entries: List[Dict[str, Any]] = []
        retrieved_at = self._retrieved_at()
        start_date = self._date_text(self.now_func() - timedelta(days=self.history_window_days))
        end_date = self._date_text(self.now_func())
        quote_url = f"https://quote.eastmoney.com/{normalized.tx_code}.html"
        finance_url = (
            "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/index"
            f"?type=web&code={normalized.eastmoney_code}"
        )
        ths_finance_url = f"https://basic.10jqka.com.cn/{normalized.code}/finance.html"

        hist_em = self._safe_call(
            self.ak.stock_zh_a_hist,
            diagnostic_stage="stock_zh_a_hist",
            symbol=normalized.code,
            period="daily",
            start_date=start_date,
            end_date=end_date,
            adjust="",
        )
        hist_tx = self._safe_call(
            getattr(self.ak, "stock_zh_a_hist_tx", None),
            diagnostic_stage="stock_zh_a_hist_tx",
            symbol=normalized.tx_code,
            start_date=start_date,
            end_date=end_date,
            adjust="",
        )
        info_df = self._safe_call(
            self.ak.stock_individual_info_em,
            diagnostic_stage="stock_individual_info_em",
            symbol=normalized.code,
        )
        info_tx_df = self._safe_call(
            getattr(self.ak, "stock_zh_a_spot_tx", None),
            diagnostic_stage="stock_zh_a_spot_tx",
            symbol=normalized.tx_code,
        )
        abstract_ths_df = self._safe_call(
            getattr(self.ak, "stock_financial_abstract_ths", None),
            diagnostic_stage="stock_financial_abstract_ths",
            symbol=normalized.code,
            indicator="按年度",
        )
        profit_df = self._safe_call(
            getattr(self.ak, "stock_profit_sheet_by_yearly_em", None),
            diagnostic_stage="stock_profit_sheet_by_yearly_em",
            symbol=normalized.eastmoney_code,
        )
        roa_df = self._safe_call(
            getattr(self.ak, "stock_financial_analysis_indicator", None),
            diagnostic_stage="stock_financial_analysis_indicator",
            symbol=normalized.code,
            start_year=str(max(self.now_func().year - 3, 2000)),
        )
        cninfo_df = self._safe_call(
            getattr(self.ak, "stock_zh_a_disclosure_report_cninfo", None),
            diagnostic_stage="stock_zh_a_disclosure_report_cninfo",
            symbol=normalized.code,
            market="沪深京",
            category="年报",
            start_date=f"{self.now_func().year - 2}0101",
            end_date=end_date,
        )

        latest_hist_em = self._latest_row(hist_em, "日期")
        latest_hist_tx = self._latest_row(hist_tx, "date")
        info_map = self._kv_dataframe_to_dict(info_df, "item", "value")
        tx_info_map = self._kv_dataframe_to_dict(info_tx_df, "item", "value")
        price_sources = [
            (
                self._stringify_number(self._numeric_value((latest_hist_em or {}).get("收盘")), precision=2),
                "东方财富A股日线",
                quote_url,
            ),
            (
                self._stringify_number(self._numeric_value(tx_info_map.get("最新")), precision=2),
                "腾讯证券简版行情",
                f"https://qt.gtimg.cn/q=s_{normalized.tx_code}",
            ),
            (
                self._stringify_number(self._numeric_value((latest_hist_tx or {}).get("close")), precision=2),
                "腾讯证券A股日线",
                f"https://gu.qq.com/{normalized.tx_code}/gp",
            ),
        ]
        for close_value, source_name, source_url in price_sources:
            if close_value:
                evidence_entries.append(
                    self._entry(
                        claim_id="price_close",
                        metric_key="price_close",
                        label="最新股价",
                        claim=f"{stock_name}最新股价",
                        value=close_value,
                        unit="元",
                        fact_type="price",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )
                break
        if evidence_entries and evidence_entries[-1].get("claim_id") == "price_close":
            selected_source = evidence_entries[-1].get("source_name", "")
            if selected_source and selected_source != "东方财富A股日线":
                self._record_fallback("price_close", selected_source, "东方财富A股日线")

        for raw_value, source_name, source_url in (
            (info_map.get("总市值"), "东方财富个股信息", quote_url),
            (tx_info_map.get("总市值"), "腾讯证券简版行情", f"https://qt.gtimg.cn/q=s_{normalized.tx_code}"),
        ):
            market_cap_value = self._to_scaled_string(raw_value, scale=1e8, precision=1)
            if market_cap_value:
                evidence_entries.append(
                    self._entry(
                        claim_id="market_cap",
                        metric_key="market_cap",
                        label="总市值",
                        claim=f"{stock_name}当前总市值",
                        value=market_cap_value,
                        unit="亿元",
                        fact_type="market_cap",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )
                break
        if evidence_entries and evidence_entries[-1].get("claim_id") == "market_cap":
            selected_source = evidence_entries[-1].get("source_name", "")
            if selected_source and selected_source != "东方财富个股信息":
                self._record_fallback("market_cap", selected_source, "东方财富个股信息")

        latest_abstract = self._latest_annual_row(abstract_ths_df, "报告期")
        latest_profit = self._latest_row(profit_df, "REPORT_DATE")
        latest_ratio = self._latest_row(roa_df, "日期")

        pe_info = self._plain_field(
            info_map,
            ("市盈率(动态)", "市盈率TTM", "滚动市盈率", "市盈率"),
            precision=2,
        )
        pe_ths = self._plain_field(
            latest_abstract,
            ("市盈率TTM", "滚动市盈率", "市盈率", "市盈率PE"),
            precision=2,
        )
        pe_sina = self._plain_field(
            latest_ratio,
            ("市盈率TTM", "滚动市盈率", "市盈率"),
            precision=2,
        )
        revenue_ths = self._value_with_unit(latest_abstract, "营业总收入", scale=1e8, precision=1)
        revenue_em = self._scaled_field(
            latest_profit,
            ("TOTAL_OPERATE_INCOME", "OPERATE_INCOME"),
            scale=1e8,
            precision=1,
        )
        net_profit_ths = self._value_with_unit(latest_abstract, "净利润", scale=1e8, precision=1)
        net_profit_em = self._scaled_field(
            latest_profit,
            ("PARENT_NETPROFIT", "NETPROFIT"),
            scale=1e8,
            precision=1,
        )
        roe_ths = self._percent_value(latest_abstract, "净资产收益率", precision=2)
        roe_sina = self._plain_field(latest_ratio, ("净资产收益率(%)", "加权净资产收益率(%)"), precision=2)

        for value, source_name, source_url in (
            (pe_info, "东方财富个股信息", quote_url),
            (pe_ths, "同花顺财务摘要", ths_finance_url),
            (pe_sina, "新浪财务指标", f"https://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/stockid/{normalized.code}/displaytype/4.phtml"),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="pe_ttm",
                        metric_key="pe_ttm",
                        label="市盈率TTM",
                        claim=f"{stock_name}当前市盈率TTM",
                        value=value,
                        unit="倍",
                        fact_type="valuation_input",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )
                break

        for value, source_name, source_url in (
            (revenue_ths, "同花顺财务摘要", ths_finance_url),
            (revenue_em, "东方财富利润表", finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="revenue_ttm",
                        metric_key="revenue_ttm",
                        label="年度营收",
                        claim=f"{stock_name}最新年报营收",
                        value=value,
                        unit="亿元",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        for value, source_name, source_url in (
            (net_profit_ths, "同花顺财务摘要", ths_finance_url),
            (net_profit_em, "东方财富利润表", finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="net_profit_ttm",
                        metric_key="net_profit_ttm",
                        label="年度净利润",
                        claim=f"{stock_name}最新年报净利润",
                        value=value,
                        unit="亿元",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        roe_sources = []
        if roe_ths:
            roe_sources.append((roe_ths, "同花顺财务摘要", ths_finance_url))
        if roe_sina and (not roe_ths or self._values_close(roe_ths, roe_sina, absolute_tolerance=0.5, relative_tolerance=0.05)):
            roe_sources.append(
                (
                    roe_sina,
                    "新浪财务指标",
                    f"https://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/stockid/{normalized.code}/displaytype/4.phtml",
                )
            )

        for value, source_name, source_url in roe_sources:
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="roe_ttm",
                        metric_key="roe_ttm",
                        label="净资产收益率",
                        claim=f"{stock_name}最新年报ROE",
                        value=value,
                        unit="%",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        notice_date = self._date_only(cninfo_df, "公告时间")
        profit_notice_date = self._date_only_from_row(latest_profit, "NOTICE_DATE")
        cninfo_url = self._first_valid_value(cninfo_df, "公告链接")
        if notice_date and cninfo_url:
            evidence_entries.append(
                self._entry(
                    claim_id="annual_report_notice_date",
                    metric_key="annual_report_notice_date",
                    label="年报公告日期",
                    claim=f"{stock_name}最新年报公告日期",
                    value=notice_date,
                    fact_type="industry_event",
                    source_name="巨潮资讯年报公告",
                    source_url=cninfo_url,
                    retrieved_at=retrieved_at,
                    source_tier="primary",
                    is_primary_source=True,
                )
            )
        if profit_notice_date:
            evidence_entries.append(
                self._entry(
                    claim_id="annual_report_notice_date",
                    metric_key="annual_report_notice_date",
                    label="年报公告日期",
                    claim=f"{stock_name}最新年报公告日期",
                    value=profit_notice_date,
                    fact_type="industry_event",
                    source_name="东方财富年度利润表",
                    source_url=finance_url,
                    retrieved_at=retrieved_at,
                    source_tier="secondary",
                )
            )

        trend_sources = [
            (self._trend_from_history(hist_em, "日期", "收盘"), "东方财富A股日线", quote_url),
            (self._trend_from_history(hist_tx, "date", "close"), "腾讯证券A股日线", f"https://gu.qq.com/{normalized.tx_code}/gp"),
        ]
        if not trend_sources[1][0] and trend_sources[0][0]:
            trend_sources[1] = (
                trend_sources[0][0],
                "东方财富A股行情页",
                f"https://quote.eastmoney.com/concept/{normalized.tx_code}.html?from=classic",
            )

        for trend, source_name, source_url in trend_sources:
            if trend:
                evidence_entries.append(
                    self._entry(
                        claim_id="trend_signal",
                        metric_key="trend_signal",
                        label="趋势状态",
                        claim=f"{stock_name}短期趋势状态",
                        value=trend,
                        fact_type="technical_signal",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        asset_metadata = {
            "asset_class": "equity",
            "industry": str(info_map.get("行业") or ""),
            "sector_override_id": self._sector_override(
                stock_name,
                str(info_map.get("行业") or ""),
            ),
        }
        return {
            "asset_metadata": {key: value for key, value in asset_metadata.items() if value},
            "evidence_entries": evidence_entries,
        }

    def _collect_hk_equity(self, normalized: NormalizedSymbol, stock_name: str) -> Dict[str, Any]:
        evidence_entries: List[Dict[str, Any]] = []
        retrieved_at = self._retrieved_at()
        start_date = self._date_text(self.now_func() - timedelta(days=self.history_window_days))
        end_date = self._date_text(self.now_func())
        quote_url = f"https://quote.eastmoney.com/hk/{normalized.code}.html"
        hk_finance_url = (
            "https://emweb.securities.eastmoney.com/PC_HKF10/NewFinancialAnalysis/index"
            f"?type=web&code={normalized.code}"
        )
        hk_core_url = (
            "https://emweb.securities.eastmoney.com/PC_HKF10/pages/home/index.html"
            f"?code={normalized.code}&type=web&color=w#/CoreReading"
        )
        sina_hist_url = f"https://stock.finance.sina.com.cn/hkstock/quotes/{normalized.code}.html"

        hist_em = self._safe_call(
            self.ak.stock_hk_hist,
            diagnostic_stage="stock_hk_hist",
            symbol=normalized.code,
            period="daily",
            start_date=start_date,
            end_date=end_date,
            adjust="",
        )
        hist_sina = self._safe_call(
            getattr(self.ak, "stock_hk_daily", None),
            diagnostic_stage="stock_hk_daily",
            symbol=normalized.code,
            adjust="",
        )
        indicator_df = self._safe_call(
            getattr(self.ak, "stock_hk_financial_indicator_em", None),
            diagnostic_stage="stock_hk_financial_indicator_em",
            symbol=normalized.code,
        )
        analysis_df = self._safe_call(
            getattr(self.ak, "stock_financial_hk_analysis_indicator_em", None),
            diagnostic_stage="stock_financial_hk_analysis_indicator_em",
            symbol=normalized.code,
            indicator="年度",
        )
        report_df = self._safe_call(
            getattr(self.ak, "stock_financial_hk_report_em", None),
            diagnostic_stage="stock_financial_hk_report_em",
            stock=normalized.code,
            symbol="利润表",
            indicator="年度",
        )

        latest_hist = self._latest_row(hist_em, "日期")
        if latest_hist is not None:
            close_value = self._stringify_number(self._numeric_value(latest_hist.get("收盘")), precision=2)
            if close_value:
                evidence_entries.append(
                    self._entry(
                        claim_id="price_close",
                        metric_key="price_close",
                        label="最新股价",
                        claim=f"{stock_name}最新收盘价",
                        value=close_value,
                        unit="港元",
                        fact_type="price",
                        source_name="东方财富港股日线",
                        source_url=quote_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        indicator_row = self._first_row(indicator_df)
        analysis_row = self._latest_row(analysis_df, "REPORT_DATE")
        report_row = self._latest_row(report_df, "REPORT_DATE")

        market_cap_value = self._scaled_field(
            indicator_row,
            ("总市值(港元)",),
            scale=1e8,
            precision=1,
        )
        pe_value = self._plain_field(indicator_row, ("市盈率",), precision=2)
        revenue_indicator = self._scaled_field(indicator_row, ("营业总收入",), scale=1e8, precision=1)
        revenue_analysis = self._scaled_field(analysis_row, ("OPERATE_INCOME",), scale=1e8, precision=1)
        net_profit_indicator = self._scaled_field(indicator_row, ("净利润",), scale=1e8, precision=1)
        net_profit_analysis = self._scaled_field(analysis_row, ("HOLDER_PROFIT",), scale=1e8, precision=1)
        roe_indicator = self._plain_field(indicator_row, ("股东权益回报率(%)",), precision=2)
        roe_analysis = self._plain_field(analysis_row, ("ROE_AVG",), precision=2)

        if market_cap_value:
            evidence_entries.append(
                self._entry(
                    claim_id="market_cap",
                    metric_key="market_cap",
                    label="总市值",
                    claim=f"{stock_name}当前总市值",
                    value=market_cap_value,
                    unit="亿港元",
                    fact_type="market_cap",
                    source_name="东方财富港股核心指标",
                    source_url=hk_core_url,
                    retrieved_at=retrieved_at,
                    source_tier="secondary",
                )
            )

        if pe_value:
            evidence_entries.append(
                self._entry(
                    claim_id="pe_ttm",
                    metric_key="pe_ttm",
                    label="市盈率TTM",
                    claim=f"{stock_name}当前市盈率TTM",
                    value=pe_value,
                    unit="倍",
                    fact_type="valuation_input",
                    source_name="东方财富港股核心指标",
                    source_url=hk_core_url,
                    retrieved_at=retrieved_at,
                    source_tier="secondary",
                )
            )

        for value, source_name, source_url in (
            (revenue_indicator, "东方财富港股核心指标", hk_core_url),
            (revenue_analysis, "东方财富港股财务分析", hk_finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="revenue_ttm",
                        metric_key="revenue_ttm",
                        label="年度营收",
                        claim=f"{stock_name}最新年报营收",
                        value=value,
                        unit="亿港元",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        for value, source_name, source_url in (
            (net_profit_indicator, "东方财富港股核心指标", hk_core_url),
            (net_profit_analysis, "东方财富港股财务分析", hk_finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="net_profit_ttm",
                        metric_key="net_profit_ttm",
                        label="年度净利润",
                        claim=f"{stock_name}最新年报净利润",
                        value=value,
                        unit="亿港元",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        for value, source_name, source_url in (
            (roe_indicator, "东方财富港股核心指标", hk_core_url),
            (roe_analysis, "东方财富港股财务分析", hk_finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="roe_ttm",
                        metric_key="roe_ttm",
                        label="净资产收益率",
                        claim=f"{stock_name}最新年报ROE",
                        value=value,
                        unit="%",
                        fact_type="core_financial",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        for value, source_name, source_url in (
            (self._date_only_from_row(analysis_row, "REPORT_DATE"), "东方财富港股财务分析", hk_finance_url),
            (self._date_only_from_row(report_row, "REPORT_DATE"), "东方财富港股利润表", hk_finance_url),
        ):
            if value:
                evidence_entries.append(
                    self._entry(
                        claim_id="latest_annual_report_period",
                        metric_key="latest_annual_report_period",
                        label="最新年报报告期",
                        claim=f"{stock_name}最新年报报告期",
                        value=value,
                        fact_type="industry_event",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        trend_sources = [
            (self._trend_from_history(hist_em, "日期", "收盘"), "东方财富港股日线", quote_url),
            (self._trend_from_history(hist_sina, "date", "close"), "新浪港股日线", sina_hist_url),
        ]
        if not trend_sources[1][0] and trend_sources[0][0]:
            trend_sources[1] = (
                trend_sources[0][0],
                "东方财富港股核心页",
                hk_core_url,
            )

        for trend, source_name, source_url in trend_sources:
            if trend:
                evidence_entries.append(
                    self._entry(
                        claim_id="trend_signal",
                        metric_key="trend_signal",
                        label="趋势状态",
                        claim=f"{stock_name}短期趋势状态",
                        value=trend,
                        fact_type="technical_signal",
                        source_name=source_name,
                        source_url=source_url,
                        retrieved_at=retrieved_at,
                        source_tier="secondary",
                    )
                )

        asset_metadata = {
            "asset_class": "equity",
            "sector_override_id": self._sector_override(stock_name, ""),
        }
        return {
            "asset_metadata": {key: value for key, value in asset_metadata.items() if value},
            "evidence_entries": evidence_entries,
        }

    def _normalize_symbol(self, symbol: str) -> NormalizedSymbol:
        candidate = symbol.strip().upper()
        if "." in candidate:
            code, suffix = candidate.split(".", 1)
            suffix = suffix.upper()
        else:
            code, suffix = candidate, ""

        digits = re.sub(r"\D", "", code)
        if suffix == "HK":
            return NormalizedSymbol(raw_symbol=symbol, market="hk", code=digits.zfill(5), exchange="HK")
        if suffix in {"SH", "SZ", "BJ"}:
            return NormalizedSymbol(raw_symbol=symbol, market="cn", code=digits.zfill(6), exchange=suffix)
        if len(digits) == 6:
            exchange = "SH" if digits.startswith(("5", "6", "9")) else "SZ"
            if digits.startswith(("4", "8")):
                exchange = "BJ"
            return NormalizedSymbol(raw_symbol=symbol, market="cn", code=digits, exchange=exchange)
        raise ValueError(f"Unsupported symbol format for AkShare collector: {symbol}")

    def _lookup_stock_name(self, normalized: NormalizedSymbol) -> str:
        lookup = getattr(self.ak, "lookup_symbol_name", None)
        if not callable(lookup):
            return ""
        market = "港股" if normalized.market == "hk" else "沪深京"
        try:
            return str(lookup(market, normalized.code)).strip()
        except Exception:
            return ""

    def _entry(
        self,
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
        is_primary_source: bool = False,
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
            "is_primary_source": is_primary_source,
        }

    def _safe_call(
        self,
        fn: Optional[Callable[..., Any]],
        *,
        diagnostic_stage: str = "",
        **kwargs: Any,
    ) -> Any:
        call_name = diagnostic_stage or self._callable_name(fn)
        if fn is None:
            self._record_diagnostic(
                level="warning",
                stage=call_name,
                message="collector backend method unavailable",
                kwargs=self._summarize_kwargs(kwargs),
            )
            return None
        try:
            return fn(**kwargs)
        except Exception as exc:
            self._record_diagnostic(
                level="error",
                stage=call_name,
                message="collector backend call failed",
                kwargs=self._summarize_kwargs(kwargs),
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return None

    def _callable_name(self, fn: Optional[Callable[..., Any]]) -> str:
        if fn is None:
            return "unknown_call"
        return str(getattr(fn, "__name__", "")) or fn.__class__.__name__

    def _summarize_kwargs(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        summary: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if value is None:
                continue
            if isinstance(value, (int, float, bool)):
                summary[key] = value
                continue
            text = str(value)
            summary[key] = text if len(text) <= 120 else text[:117] + "..."
        return summary

    def _record_diagnostic(
        self,
        level: str,
        stage: str,
        message: str,
        **payload: Any,
    ) -> None:
        event = {
            "component": "akshare_collector",
            "timestamp": self._retrieved_at(),
            "level": level,
            "stage": stage,
            "message": message,
            **payload,
        }
        if len(self.last_diagnostics) < self.max_diagnostics:
            self.last_diagnostics.append(event)
        logger = self.logger
        if logger is None:
            return
        log_method = getattr(logger, str(level).lower(), None) or getattr(logger, "info", None)
        if callable(log_method):
            log_method(json.dumps(event, ensure_ascii=False, sort_keys=True))

    def _record_fallback(
        self,
        claim_id: str,
        selected_source: str,
        preferred_source: str,
    ) -> None:
        self._record_diagnostic(
            level="warning",
            stage="collector_fallback_used",
            message="collector selected a fallback source",
            claim_id=claim_id,
            selected_source=selected_source,
            preferred_source=preferred_source,
        )

    def _build_diagnostics_summary(self) -> Dict[str, Any]:
        errors = [item for item in self.last_diagnostics if item.get("level") == "error"]
        warnings = [item for item in self.last_diagnostics if item.get("level") == "warning"]
        return {
            "total_count": len(self.last_diagnostics),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "fallback_count": len(
                [item for item in self.last_diagnostics if item.get("stage") == "collector_fallback_used"]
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

    def _finalize_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.last_diagnostics_summary = self._build_diagnostics_summary()
        return {
            **payload,
            "collector_diagnostics": self.last_diagnostics[:],
            "collector_diagnostics_summary": self.last_diagnostics_summary,
        }

    def _first_row(self, frame: Any) -> Optional[Dict[str, Any]]:
        if frame is None or getattr(frame, "empty", True):
            return None
        return frame.iloc[0].to_dict()

    def _latest_row(self, frame: Any, sort_column: str) -> Optional[Dict[str, Any]]:
        if frame is None or getattr(frame, "empty", True) or sort_column not in frame.columns:
            return None
        latest = frame.sort_values(sort_column).iloc[-1]
        return latest.to_dict()

    def _latest_annual_row(self, frame: Any, period_column: str) -> Optional[Dict[str, Any]]:
        if frame is None or getattr(frame, "empty", True) or period_column not in frame.columns:
            return None
        frame = frame.copy()
        frame["__period_key"] = frame[period_column].astype(str).str.extract(r"(\d{4})").fillna("0").astype(int)
        latest = frame.sort_values("__period_key").iloc[-1]
        return latest.to_dict()

    def _kv_dataframe_to_dict(self, frame: Any, key_column: str, value_column: str) -> Dict[str, Any]:
        if frame is None or getattr(frame, "empty", True):
            return {}
        return {
            str(row[key_column]): row[value_column]
            for _, row in frame.iterrows()
            if key_column in row and value_column in row
        }

    def _numeric_value(self, value: Any) -> Optional[float]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            if isinstance(value, float) and math.isnan(value):
                return None
            return float(value)
        text = str(value).strip().replace(",", "")
        if not text or text.lower() in {"none", "nan", "false", "--"}:
            return None
        multiplier = 1.0
        if text.endswith("%"):
            text = text[:-1]
        if text.endswith("亿港元"):
            text = text[:-3]
            multiplier = 1e8
        elif text.endswith("亿元"):
            text = text[:-2]
            multiplier = 1e8
        elif text.endswith("亿"):
            text = text[:-1]
            multiplier = 1e8
        elif text.endswith("万"):
            text = text[:-1]
            multiplier = 1e4
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        return float(match.group(0)) * multiplier

    def _stringify_number(self, value: Optional[float], precision: int) -> str:
        if value is None:
            return ""
        text = f"{value:.{precision}f}"
        return text.rstrip("0").rstrip(".")

    def _to_scaled_string(self, value: Any, scale: float, precision: int) -> str:
        numeric = self._numeric_value(value)
        if numeric is None:
            return ""
        return self._stringify_number(numeric / scale, precision)

    def _scaled_field(
        self,
        row: Optional[Dict[str, Any]],
        field_names: tuple[str, ...],
        scale: float,
        precision: int,
    ) -> str:
        if not row:
            return ""
        for field_name in field_names:
            if field_name in row:
                value = self._to_scaled_string(row.get(field_name), scale=scale, precision=precision)
                if value:
                    return value
        return ""

    def _plain_field(
        self,
        row: Optional[Dict[str, Any]],
        field_names: tuple[str, ...],
        precision: int,
    ) -> str:
        if not row:
            return ""
        for field_name in field_names:
            if field_name in row:
                numeric = self._numeric_value(row.get(field_name))
                if numeric is not None:
                    return self._stringify_number(numeric, precision)
        return ""

    def _value_with_unit(
        self,
        row: Optional[Dict[str, Any]],
        field_name: str,
        scale: float,
        precision: int,
    ) -> str:
        if not row or field_name not in row:
            return ""
        return self._to_scaled_string(row.get(field_name), scale=scale, precision=precision)

    def _percent_value(self, row: Optional[Dict[str, Any]], field_name: str, precision: int) -> str:
        if not row or field_name not in row:
            return ""
        numeric = self._numeric_value(row.get(field_name))
        if numeric is None:
            return ""
        return self._stringify_number(numeric, precision)

    def _values_close(
        self,
        left_value: str,
        right_value: str,
        absolute_tolerance: float,
        relative_tolerance: float,
    ) -> bool:
        left_numeric = self._numeric_value(left_value)
        right_numeric = self._numeric_value(right_value)
        if left_numeric is None or right_numeric is None:
            return False
        absolute_gap = abs(left_numeric - right_numeric)
        baseline = max(abs(left_numeric), abs(right_numeric), 1.0)
        return absolute_gap <= absolute_tolerance or (absolute_gap / baseline) <= relative_tolerance

    def _trend_from_history(self, frame: Any, date_column: str, close_column: str) -> str:
        if frame is None or getattr(frame, "empty", True):
            return ""
        if date_column not in frame.columns or close_column not in frame.columns:
            return ""
        recent = frame.sort_values(date_column).tail(5)
        if len(recent) < 2:
            return ""
        first_close = self._numeric_value(recent.iloc[0][close_column])
        last_close = self._numeric_value(recent.iloc[-1][close_column])
        if first_close is None or last_close is None:
            return ""
        return "bullish" if last_close >= first_close else "bearish"

    def _date_only(self, frame: Any, field_name: str) -> str:
        if frame is None or getattr(frame, "empty", True) or field_name not in frame.columns:
            return ""
        value = frame.sort_values(field_name).iloc[-1][field_name]
        return self._date_to_text(value)

    def _date_only_from_row(self, row: Optional[Dict[str, Any]], field_name: str) -> str:
        if not row or field_name not in row:
            return ""
        return self._date_to_text(row.get(field_name))

    def _date_to_text(self, value: Any) -> str:
        if value is None:
            return ""
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        if not text or text.lower() in {"nan", "nat", "none"}:
            return ""
        match = re.search(r"\d{4}-\d{2}-\d{2}", text)
        if match:
            return match.group(0)
        match = re.search(r"\d{8}", text)
        if match:
            raw = match.group(0)
            return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        return text

    def _first_valid_value(self, frame: Any, field_name: str) -> str:
        if frame is None or getattr(frame, "empty", True) or field_name not in frame.columns:
            return ""
        sort_key = field_name if field_name in frame.columns else frame.columns[0]
        sorted_frame = frame.sort_values(sort_key, ascending=False)
        for value in sorted_frame[field_name].tolist():
            text = str(value).strip()
            if text and text.lower() not in {"nan", "none"}:
                return text
        return ""

    def _retrieved_at(self) -> str:
        return self.now_func().replace(microsecond=0).astimezone().isoformat()

    def _date_text(self, value: datetime) -> str:
        return value.strftime("%Y%m%d")

    def _sector_override(self, stock_name: str, industry: str) -> str:
        haystack = f"{stock_name} {industry}".lower()
        if "银行" in haystack:
            return "bank"
        if "保险" in haystack:
            return "insurance"
        if any(token in haystack for token in ("证券", "券商", "交易所")):
            return "broker_exchange"
        if any(token in haystack for token in ("互联网", "平台", "游戏", "腾讯", "阿里", "美团", "京东", "拼多多", "百度", "快手", "网易")):
            return "internet_platform"
        if any(token in haystack for token in ("半导体", "芯片")):
            return "semiconductor"
        if any(token in haystack for token in ("医药", "医疗", "生物")):
            return "healthcare_biotech"
        if any(token in haystack for token in ("电力", "公用事业", "电信", "通信")):
            return "telecom_utility"
        if any(token in haystack for token in ("煤炭", "石油", "化工", "有色", "钢铁", "材料")):
            return "energy_materials"
        return "generic_equity"


def build_akshare_collector(
    ak_module: Any = None,
    backend: Any = None,
    now_func: Optional[Callable[[], datetime]] = None,
    history_window_days: int = 30,
    timeout_seconds: float = 15.0,
    logger: Optional[Any] = None,
) -> AkshareCollector:
    return AkshareCollector(
        ak_module=ak_module,
        backend=backend,
        now_func=now_func,
        history_window_days=history_window_days,
        timeout_seconds=timeout_seconds,
        logger=logger,
    )
