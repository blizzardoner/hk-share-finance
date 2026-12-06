from __future__ import annotations

import json
import math
import re
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable


DEFAULT_MIN_MARKET_CAP_HKD = 10_000_000_000.0  # 100亿港币

_CURRENCY_MAP = {
    "港币": "HKD",
    "港元": "HKD",
    "人民币": "CNY",
    "美元": "USD",
    "日元": "JPY",
    "英镑": "GBP",
    "欧元": "EUR",
    "新加坡元": "SGD",
    "加拿大元": "CAD",
    "澳大利亚元": "AUD",
    "澳元": "AUD",
    "新西兰元": "NZD",
    "瑞士法郎": "CHF",
    "韩元": "KRW",
    "泰铢": "THB",
    "马来西亚林吉特": "MYR",
    "林吉特": "MYR",
    "台币": "TWD",
    "新台币": "TWD",
}

_SPECIE_MARKERS = ("特殊说明", "获分派", "获发", "实物分派", "以股分派", "分派股份")
_CASH_DECLARED_RE = re.compile(r"每股派\s*([^\d()（）,，]+?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:元|港元|港币)?")
_CASH_NUM_FIRST_RE = re.compile(r"每股派\s*([0-9]+(?:\.[0-9]+)?)\s*([^\d()（）,，]+)")
_HKD_EQUIV_RE = re.compile(
    r"相当于\s*(?:计算值)?\s*(?:(?:港币|港元)\s*([0-9]+(?:\.[0-9]+)?)|([0-9]+(?:\.[0-9]+)?)\s*(?:港元|港币|\(计算值\)|（计算值）))"
)
_BONUS_TRANSFER_RE = re.compile(r"每([0-9]+(?:\.[0-9]+)?)股(?:派送|送|转增|转)([0-9]+(?:\.[0-9]+)?)股")
_SPLIT_RE = re.compile(r"(?:每)?([0-9]+(?:\.[0-9]+)?)(?:股)?拆([0-9]+(?:\.[0-9]+)?)(?:股)?")
_CONSOL_RE = re.compile(r"(?:每)?([0-9]+(?:\.[0-9]+)?)(?:股)?合([0-9]+(?:\.[0-9]+)?)(?:股)?")


_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    match = _ISO_DATE_RE.search(text)
    if match:
        return match.group(0)
    return text[:10] if len(text) >= 10 else None


def _num(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, (int, float)) and math.isfinite(float(value)) else None


def _positive_finite(value: Any) -> bool:
    number = _num(value)
    return number is not None and number > 0


def normalize_hk_code(value: Any) -> str:
    raw = str(value or "").strip().split(".")[0]
    return raw.zfill(5) if raw.isdigit() else raw


def is_rmb_counter(code: str, name: str = "", is_cny_code: Any = None) -> bool:
    return (
        code.startswith("8")
        or is_cny_code == 1
        or str(name or "").strip().upper().endswith("-R")
    )


def parse_hk_dividend_plan(plan: Any) -> dict[str, Any]:
    text = str(plan or "").strip()
    if not text:
        return {
            "cash_hkd": None,
            "declared_currency": None,
            "declared_cash": None,
            "is_specie": False,
            "share_multiplier": 1.0,
        }

    is_specie = any(marker in text for marker in _SPECIE_MARKERS)
    cash_hkd: float | None = None
    declared_currency: str | None = None
    declared_cash: float | None = None

    if not is_specie:
        declared_match = _CASH_DECLARED_RE.search(text)
        num_first_match = None if declared_match else _CASH_NUM_FIRST_RE.search(text)
        if declared_match:
            raw_curr = declared_match.group(1).strip()
            declared_cash = float(declared_match.group(2))
            declared_currency = _CURRENCY_MAP.get(raw_curr, raw_curr)
        elif num_first_match:
            declared_cash = float(num_first_match.group(1))
            raw_curr = num_first_match.group(2).strip()
            declared_currency = _CURRENCY_MAP.get(raw_curr, raw_curr)
        if declared_currency == "HKD" and declared_cash is not None:
            cash_hkd = declared_cash
        elif declared_cash is not None:
            equiv_match = _HKD_EQUIV_RE.search(text)
            if equiv_match:
                raw_equiv = equiv_match.group(1) or equiv_match.group(2)
                if raw_equiv:
                    cash_hkd = float(raw_equiv)

    share_multiplier = 1.0
    bonus_add_ratio = 0.0
    for base_str, add_str in _BONUS_TRANSFER_RE.findall(text):
        base = float(base_str)
        add = float(add_str)
        if base > 0 and add > 0:
            bonus_add_ratio += add / base
    if bonus_add_ratio > 0:
        share_multiplier *= 1.0 + bonus_add_ratio

    for old_str, new_str in _SPLIT_RE.findall(text):
        old_n, new_n = float(old_str), float(new_str)
        if old_n > 0 and new_n > 0:
            share_multiplier *= new_n / old_n

    for old_str, new_str in _CONSOL_RE.findall(text):
        old_n, new_n = float(old_str), float(new_str)
        if old_n > 0 and new_n > 0:
            share_multiplier *= new_n / old_n

    return {
        "cash_hkd": cash_hkd,
        "declared_currency": declared_currency,
        "declared_cash": declared_cash,
        "is_specie": is_specie,
        "share_multiplier": share_multiplier,
    }


def _normalize_fy_end(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    parts = text.split("-")
    if len(parts) == 2 and all(part.isdigit() for part in parts):
        return f"{int(parts[0]):02d}-{int(parts[1]):02d}"
    return text


def normalize_stock(
    *,
    indicator: dict[str, Any],
    org: dict[str, Any] | None = None,
    sec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    org = org or {}
    sec = sec or {}
    code = normalize_hk_code(indicator.get("SECURITY_CODE") or org.get("SECURITY_CODE") or sec.get("SECURITY_CODE"))
    name = str(indicator.get("SECURITY_NAME_ABBR") or org.get("SECURITY_NAME_ABBR") or sec.get("SECURITY_NAME_ABBR") or "").strip()
    total_market_cap = _num(indicator.get("TOTAL_MARKET_CAP"))
    hk_market_cap = _num(indicator.get("HKSK_MARKET_CAP"))
    total_shares = _num(indicator.get("ISSUED_COMMON_SHARES"))
    hk_shares = _num(indicator.get("HK_COMMON_SHARES")) or _num(org.get("HK_SHARES"))
    derived_price = (
        total_market_cap / total_shares
        if _positive_finite(total_market_cap) and _positive_finite(total_shares)
        else None
    )
    sh_connect = str(sec.get("GANGGUTONGBIAODIHU") or "").strip() == "是"
    sz_connect = str(sec.get("GANGGUTONGBIAODISHEN") or "").strip() == "是"
    return {
        "code": code,
        "secucode": f"{code}.HK",
        "name": name,
        "en_name": (org.get("ORG_EN_ABBR") or None),
        "exchange": "HK",
        "board": sec.get("BOARD") or org.get("BELONG_MARKET") or "主板",
        "security_type": sec.get("SECURITY_TYPE") or None,
        "org_type": indicator.get("ORG_TYPE") or org.get("ORG_TYPE") or None,
        "industry": org.get("BELONG_INDUSTRY") or None,
        "listing_date": _date(sec.get("LISTING_DATE") or org.get("LISTING_DATE")),
        "fiscal_year_end": _normalize_fy_end(sec.get("YEAR_SETTLE_DAY") or org.get("YEAR_SETTLE_DAY") or indicator.get("FISCAL_YEAR")),
        "stock_connect": sh_connect or sz_connect,
        "sh_connect": sh_connect,
        "sz_connect": sz_connect,
        "price": derived_price,
        "change_pct": None,
        "pe_ratio": _num(indicator.get("PE_TTM")),
        "pb_ratio": _num(indicator.get("PB_TTM")),
        "market_cap": total_market_cap,
        "hk_market_cap": hk_market_cap,
        "total_shares": total_shares,
        "hk_shares": hk_shares,
        "quote_currency": "HKD",
        "statement_currency": "CNY",
        "is_cny_code": indicator.get("IS_CNY_CODE"),
    }


def merge_live_quotes(
    stocks: Iterable[dict[str, Any]],
    quotes: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    quote_map = {
        normalize_hk_code(row.get("f12")): row
        for row in quotes
        if row.get("f12")
    }
    merged: list[dict[str, Any]] = []
    for stock in stocks:
        quote = quote_map.get(stock["code"])
        if not quote:
            merged.append(dict(stock))
            continue
        updated = dict(stock)
        price = _num(quote.get("f2"))
        change_pct = _num(quote.get("f3"))
        pe_ttm = _num(quote.get("f115"))
        if pe_ttm is None:
            pe_ttm = _num(quote.get("f9"))
        pb_ratio = _num(quote.get("f23"))
        market_cap = _num(quote.get("f20"))
        hk_market_cap = _num(quote.get("f21"))
        total_shares = _num(quote.get("f38"))
        hk_shares = _num(quote.get("f39"))
        industry = quote.get("f100")
        if price is not None and price > 0:
            updated["price"] = price
        if change_pct is not None:
            updated["change_pct"] = change_pct
        if pe_ttm is not None:
            updated["pe_ratio"] = pe_ttm
        if pb_ratio is not None:
            updated["pb_ratio"] = pb_ratio
        if market_cap is not None and market_cap > 0:
            updated["market_cap"] = market_cap
        if hk_market_cap is not None and hk_market_cap > 0:
            updated["hk_market_cap"] = hk_market_cap
        if total_shares is not None and total_shares > 0:
            updated["total_shares"] = total_shares
        if hk_shares is not None and hk_shares > 0:
            updated["hk_shares"] = hk_shares
        if not updated.get("industry") and industry and str(industry) != "-":
            updated["industry"] = str(industry)
        merged.append(updated)
    return merged


def filter_hk_universe(
    stocks: Iterable[dict[str, Any]],
    *,
    min_market_cap: float = DEFAULT_MIN_MARKET_CAP_HKD,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for stock in stocks:
        code = normalize_hk_code(stock.get("code"))
        if not code or code in seen:
            continue
        if is_rmb_counter(code, str(stock.get("name") or ""), stock.get("is_cny_code")):
            continue
        market_cap = _num(stock.get("market_cap"))
        if market_cap is None or market_cap < min_market_cap:
            continue
        seen.add(code)
        cleaned = dict(stock)
        cleaned.pop("is_cny_code", None)
        result.append(cleaned)
    return sorted(result, key=lambda item: (-float(item["market_cap"]), item["code"]))


def normalize_financial(row: dict[str, Any]) -> dict[str, Any]:
    period = _date(row.get("REPORT_DATE"))
    std_period = _date(row.get("STD_REPORT_DATE")) or period
    date_type = str(row.get("DATE_TYPE_CODE") or "").strip()
    report_type = row.get("REPORT_TYPE") or None
    is_annual = date_type == "001" or (report_type is not None and "年报" in str(report_type))
    roe = _num(row.get("ROE_AVG"))
    if roe is None and is_annual:
        roe = _num(row.get("ROE_YEARLY"))
    return {
        "code": normalize_hk_code(row.get("SECURITY_CODE")),
        "period": period,
        "std_period": std_period,
        "std_year": int(std_period[:4]) if std_period and std_period[:4].isdigit() else None,
        "period_name": report_type,
        "date_type": date_type or None,
        "is_annual": is_annual,
        "fiscal_year_end": _normalize_fy_end(row.get("FISCAL_YEAR")),
        "org_type": row.get("ORG_TYPE") or None,
        "currency": "CNY",
        "revenue": _num(row.get("OPERATE_INCOME")),
        "gross_profit": _num(row.get("GROSS_PROFIT")),
        "net_profit": _num(row.get("HOLDER_PROFIT")),
        "revenue_yoy": _num(row.get("OPERATE_INCOME_YOY")),
        "net_profit_yoy": _num(row.get("HOLDER_PROFIT_YOY")),
        "eps": _num(row.get("BASIC_EPS")),
        "diluted_eps": _num(row.get("DILUTED_EPS")),
        "bps": _num(row.get("BPS")),
        "operating_cash_per_share": _num(row.get("PER_NETCASH_OPERATE")),
        "roe": roe,
        "roe_yearly": _num(row.get("ROE_YEARLY")),
        "roic": _num(row.get("ROIC_YEARLY")),
        "roa": _num(row.get("ROA")),
        "gross_margin": _num(row.get("GROSS_PROFIT_RATIO")),
        "net_margin": _num(row.get("NET_PROFIT_RATIO")),
        "debt_ratio": _num(row.get("DEBT_ASSET_RATIO")),
        "current_ratio": _num(row.get("CURRENT_RATIO")),
        "assets": _num(row.get("TOTAL_ASSETS")),
        "liabilities": _num(row.get("TOTAL_LIABILITIES")),
        "equity": _num(row.get("TOTAL_PARENT_EQUITY")),
        "operating_cash_flow": _num(row.get("NETCASH_OPERATE")),
        "investing_cash_flow": _num(row.get("NETCASH_INVEST")),
        "financing_cash_flow": _num(row.get("NETCASH_FINANCE")),
        "total_shares": _num(row.get("ISSUED_COMMON_SHARES")),
        "net_interest_income": _num(row.get("NET_INTEREST_INCOME")),
        "premium_income": _num(row.get("PREMIUM_INCOME")),
        "loan_deposit": _num(row.get("LOAN_DEPOSIT")),
    }


def dedupe_financials(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        code = row.get("code") or ""
        period = row.get("period") or ""
        if not code or not period:
            continue
        key = (code, period)
        current = latest.get(key)
        if current is None:
            latest[key] = row
        else:
            # Prefer row with more non-null financial metrics
            cur_score = sum(value is not None for value in current.values())
            new_score = sum(value is not None for value in row.values())
            if new_score >= cur_score:
                latest[key] = row
    return list(latest.values())


def backfill_balance_and_roe(
    financials: Iterable[dict[str, Any]],
    balance_rows: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    # Map (code, period) -> {assets, liabilities, equity}
    item_targets = {
        "总资产": "assets",
        "资产总计": "assets",
        "总负债": "liabilities",
        "负债总计": "liabilities",
        "归属于母公司股东权益": "equity",
    }
    by_period_balance: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for row in balance_rows:
        code = normalize_hk_code(row.get("SECURITY_CODE"))
        period = _date(row.get("REPORT_DATE"))
        target = item_targets.get(str(row.get("STD_ITEM_NAME") or "").strip())
        amount = _num(row.get("AMOUNT"))
        if code and period and target and amount is not None:
            by_period_balance[(code, period)][target] = float(amount)

    enriched = [dict(row) for row in financials]
    for row in enriched:
        patch = by_period_balance.get((row.get("code") or "", row.get("period") or ""))
        if not patch:
            continue
        for field in ("assets", "liabilities", "equity"):
            if row.get(field) is None and field in patch:
                row[field] = patch[field]
        if row.get("debt_ratio") is None and _positive_finite(row.get("assets")) and row.get("liabilities") is not None:
            row["debt_ratio"] = float(row["liabilities"]) / float(row["assets"]) * 100.0

    # Derive missing annual ROE from consecutive annual parent equity when available
    annual_by_company: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for row in enriched:
        if row.get("is_annual") and isinstance(row.get("std_year"), int):
            annual_by_company[row["code"]][row["std_year"]] = row

    for by_year in annual_by_company.values():
        for year, row in by_year.items():
            if row.get("roe") is not None:
                continue
            profit = _num(row.get("net_profit"))
            eq_curr = _num(row.get("equity"))
            prev_row = by_year.get(year - 1)
            eq_prev = _num(prev_row.get("equity")) if prev_row else None
            if profit is None or not _positive_finite(eq_curr):
                continue
            denom = (float(eq_curr) + float(eq_prev)) / 2.0 if _positive_finite(eq_prev) else float(eq_curr)
            if denom > 0:
                row["roe"] = float(profit) / denom * 100.0
    return enriched


def normalize_dividend(row: dict[str, Any]) -> dict[str, Any]:
    plan = row.get("PLAN_EXPLAIN") or None
    parsed = parse_hk_dividend_plan(plan)
    return {
        "code": normalize_hk_code(row.get("SECURITY_CODE")),
        "assign_period": (str(row.get("ASSIGN_PERIOD") or "").strip() or None),
        "progress": (str(row.get("ASSIGN_PROGRESS") or "").strip() or None),
        "plan": plan,
        "notice_date": _date(row.get("NOTICE_DATE")),
        "ex_date": _date(row.get("EX_DIVIDEND_DATE")),
        "record_date": _date(row.get("RECORD_DATE")),
        "pay_date": _date(row.get("DIVIDEND_DATE")),
        "cash_hkd": parsed["cash_hkd"],
        "declared_currency": parsed["declared_currency"],
        "declared_cash": parsed["declared_cash"],
        "is_specie": parsed["is_specie"],
        "share_multiplier": parsed["share_multiplier"],
    }


def ranking_end_year(as_of: date) -> int:
    return as_of.year - (1 if as_of.month >= 5 else 2)


def dividend_ranking_end_year(as_of: date) -> int:
    return as_of.year - (1 if as_of.month >= 9 else 2)


def infer_fy_offsets(annual_financials: Iterable[dict[str, Any]]) -> dict[str, int]:
    offsets: dict[str, int] = {}
    for row in annual_financials:
        if not row.get("is_annual"):
            continue
        code = row.get("code")
        period = row.get("period") or ""
        std_period = row.get("std_period") or ""
        if code and period[:4].isdigit() and std_period[:4].isdigit():
            offsets[code] = int(period[:4]) - int(std_period[:4])
    return offsets


def _listed_for_full_window(stock: dict[str, Any], start_year: int) -> bool:
    listing_date = stock.get("listing_date")
    return bool(listing_date and listing_date <= f"{start_year}-01-01")


def annotate_split_adjusted_dividends(dividends: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in dividends:
        by_code[row["code"]].append(dict(row))

    annotated: list[dict[str, Any]] = []
    for code, rows in by_code.items():
        # Collect distinct implemented corporate actions that alter share count
        action_by_date: dict[str, float] = {}
        for row in rows:
            mult = _num(row.get("share_multiplier"))
            ex_date = row.get("ex_date")
            if (
                mult is not None
                and mult > 0
                and abs(mult - 1.0) > 1e-9
                and ex_date
                and "实施" in str(row.get("progress") or "")
            ):
                action_by_date[ex_date] = action_by_date.get(ex_date, 1.0) * float(mult)

        sorted_actions = sorted(action_by_date.items())
        for row in rows:
            cash = _num(row.get("cash_hkd"))
            ex_date = row.get("ex_date")
            if cash is not None and ex_date:
                # Actions on or after this ex_date split the shares that received this dividend
                factor = 1.0
                for action_date, mult in sorted_actions:
                    if action_date >= ex_date:
                        factor *= mult
                row["split_factor"] = factor
                row["adjusted_cash_hkd"] = cash / factor if factor > 0 else None
            else:
                row["split_factor"] = 1.0
                row["adjusted_cash_hkd"] = cash
            annotated.append(row)
    return annotated


def _dedupe_dividends(dividends: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in dividends:
        key = (
            row.get("code"),
            row.get("assign_period") or "",
            row.get("ex_date") or row.get("record_date") or row.get("notice_date") or "",
            row.get("plan") or "",
        )
        current = latest.get(key)
        if current is None or (row.get("notice_date") or "") >= (current.get("notice_date") or ""):
            latest[key] = row
    return list(latest.values())


def build_dividend_rankings(
    stocks: Iterable[dict[str, Any]],
    dividends: Iterable[dict[str, Any]],
    end_year: int,
    periods: tuple[int, ...] = (1, 3, 5, 10),
    fy_offsets: dict[str, int] | None = None,
) -> dict[int, list[dict[str, Any]]]:
    offsets = fy_offsets or {}
    deduped = _dedupe_dividends(dividends)
    adjusted = annotate_split_adjusted_dividends(deduped)

    # First index named-period standard years by (code, ex_date) so same-day special dividends inherit them
    named_year_by_ex: dict[tuple[str, str], int] = {}
    for row in adjusted:
        period_str = str(row.get("assign_period") or "")
        ex_date = row.get("ex_date")
        if len(period_str) >= 4 and period_str[:4].isdigit() and ex_date:
            code = row["code"]
            named_year_by_ex[(code, ex_date)] = int(period_str[:4]) - offsets.get(code, 0)

    annual_dps: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for row in adjusted:
        if "实施" not in str(row.get("progress") or ""):
            continue
        if row.get("is_specie"):
            continue
        adj_cash = _num(row.get("adjusted_cash_hkd"))
        if not adj_cash or adj_cash <= 0:
            continue
        code = row["code"]
        period_str = str(row.get("assign_period") or "")
        ex_date = row.get("ex_date") or ""
        std_year: int | None = None
        if len(period_str) >= 4 and period_str[:4].isdigit():
            std_year = int(period_str[:4]) - offsets.get(code, 0)
        elif ex_date and ex_date[:4].isdigit():
            if (code, ex_date) in named_year_by_ex:
                std_year = named_year_by_ex[(code, ex_date)]
            else:
                ex_year = int(ex_date[:4])
                ex_month = int(ex_date[5:7]) if len(ex_date) >= 7 and ex_date[5:7].isdigit() else 12
                std_year = ex_year - 1 if ex_month <= 8 else ex_year
        if std_year is not None:
            annual_dps[code][std_year] += float(adj_cash)

    rankings: dict[int, list[dict[str, Any]]] = {}
    stock_list = list(stocks)
    for years in periods:
        start_year = end_year - years + 1
        rows: list[dict[str, Any]] = []
        for stock in stock_list:
            price = _num(stock.get("price"))
            if not _positive_finite(price) or not _listed_for_full_window(stock, start_year):
                continue
            yearly = annual_dps.get(stock["code"], {})
            payouts = [yearly.get(year, 0.0) for year in range(start_year, end_year + 1)]
            avg_dps = sum(payouts) / years
            rows.append({
                "code": stock["code"],
                "yield": avg_dps / float(price) * 100.0,
                "avg_dps_hkd": avg_dps,
                "dividend_years": sum(value > 0 for value in payouts),
            })
        rankings[years] = sorted(rows, key=lambda row: (-row["yield"], row["code"]))
    return rankings


def _percentiles(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    ordered = sorted((float(row[key]), row["code"]) for row in rows)
    if len(ordered) == 1:
        return {rows[0]["code"]: 100.0}
    result: dict[str, float] = {}
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][0] == ordered[index][0]:
            end += 1
        percentile = (index + (end - index - 1) / 2) / (len(ordered) - 1) * 100.0
        for _, code in ordered[index:end]:
            result[code] = percentile
        index = end
    return result


def _index_annuals(annual_financials: Iterable[dict[str, Any]]) -> dict[str, dict[int, dict[str, Any]]]:
    by_company: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for row in annual_financials:
        if not row.get("is_annual"):
            continue
        std_year = row.get("std_year")
        if not isinstance(std_year, int):
            std_period = str(row.get("std_period") or row.get("period") or "")
            if std_period[:4].isdigit():
                std_year = int(std_period[:4])
        if isinstance(std_year, int) and row.get("code"):
            by_company[str(row["code"])][std_year] = row
    return by_company


def build_peg_rankings(
    stocks: Iterable[dict[str, Any]],
    annual_financials: Iterable[dict[str, Any]],
    end_year: int,
    periods: tuple[int, ...] = (1, 3, 5, 10),
) -> dict[int, list[dict[str, Any]]]:
    by_company = _index_annuals(annual_financials)
    rankings: dict[int, list[dict[str, Any]]] = {}
    stock_list = list(stocks)
    for years in periods:
        start_year = end_year - years
        year_range = range(start_year, end_year + 1)
        rows: list[dict[str, Any]] = []
        for stock in stock_list:
            company = by_company.get(stock["code"], {})
            required = [company.get(year) for year in year_range]
            listed_for_window = _listed_for_full_window(stock, start_year)
            pe_ratio = _num(stock.get("pe_ratio"))
            profits = [_num(row.get("net_profit")) if row is not None else None for row in required]
            item = {
                "code": stock["code"],
                "pe_ratio": pe_ratio,
                "profit_growth_pct": None,
                "peg": None,
                "start_year": start_year,
                "end_year": end_year,
                "start_profit": profits[0],
                "end_profit": profits[-1],
                "invalid_reason": None,
            }
            data_reason = None
            if not listed_for_window:
                data_reason = f"上市时间不足{years}年"
            elif any(row is None for row in required):
                missing_year = next(year for year, row in zip(year_range, required) if row is None)
                data_reason = f"缺少{missing_year}财年年报"
            elif any(value is None for value in profits):
                missing_year = next(year for year, value in zip(year_range, profits) if value is None)
                data_reason = f"{missing_year}财年归母净利润缺失"
            elif any(not _positive_finite(value) for value in profits):
                invalid_year = next(year for year, value in zip(year_range, profits) if not _positive_finite(value))
                data_reason = f"{invalid_year}财年归母净利润非正"
            else:
                start_profit, end_profit = float(profits[0]), float(profits[-1])
                growth = ((end_profit / start_profit) ** (1 / years) - 1) * 100.0
                item["profit_growth_pct"] = growth
                if not _positive_finite(growth):
                    growth_name = "1年增长率" if years == 1 else f"{years}年CAGR"
                    data_reason = f"归母净利润{growth_name}非正"

            if data_reason and not listed_for_window:
                item["invalid_reason"] = data_reason
            elif pe_ratio is None:
                item["invalid_reason"] = "市盈率(TTM)缺失"
            elif not _positive_finite(pe_ratio):
                item["invalid_reason"] = "市盈率(TTM)非正"
            elif data_reason:
                item["invalid_reason"] = data_reason
            else:
                item["peg"] = float(pe_ratio) / float(item["profit_growth_pct"])
            rows.append(item)
        rankings[years] = sorted(rows, key=lambda row: (
            row["peg"] is None,
            row["peg"] if row["peg"] is not None else 0,
            row["code"],
        ))
    return rankings


def build_performance_rankings(
    stocks: Iterable[dict[str, Any]],
    annual_financials: Iterable[dict[str, Any]],
    end_year: int,
    periods: tuple[int, ...] = (1, 3, 5, 10),
) -> dict[int, list[dict[str, Any]]]:
    by_company = _index_annuals(annual_financials)
    rankings: dict[int, list[dict[str, Any]]] = {}
    stock_list = list(stocks)
    for years in periods:
        baseline_year = end_year - years
        candidates: list[dict[str, Any]] = []
        for stock in stock_list:
            if not _listed_for_full_window(stock, baseline_year):
                continue
            company = by_company.get(stock["code"], {})
            required = [company.get(year) for year in range(baseline_year, end_year + 1)]
            if any(row is None for row in required):
                continue
            baseline, latest = required[0], required[-1]
            revenue_start, revenue_end = _num(baseline.get("revenue")), _num(latest.get("revenue"))
            profit_start, profit_end = _num(baseline.get("net_profit")), _num(latest.get("net_profit"))
            target = required[1:]
            roes = [_num(row.get("roe")) for row in target]
            profits = [_num(row.get("net_profit")) for row in target]
            if not revenue_start or not revenue_end or not profit_start or not profit_end:
                continue
            if (
                min(revenue_start, revenue_end, profit_start, profit_end) <= 0
                or any(value is None for value in roes)
                or any(value is None for value in profits)
            ):
                continue
            candidates.append({
                "code": stock["code"],
                "revenue_cagr": ((float(revenue_end) / float(revenue_start)) ** (1 / years) - 1) * 100.0,
                "profit_cagr": ((float(profit_end) / float(profit_start)) ** (1 / years) - 1) * 100.0,
                "avg_roe": sum(float(v) for v in roes) / years,
                "profitable_years": sum(float(value) > 0 for value in profits),
            })

        metric_weights = {
            "revenue_cagr": 0.3,
            "profit_cagr": 0.3,
            "avg_roe": 0.3,
            "profitable_years": 0.1,
        }
        percentiles = {key: _percentiles(candidates, key) for key in metric_weights} if candidates else {}
        for row in candidates:
            row["score"] = sum(percentiles[key][row["code"]] * weight for key, weight in metric_weights.items())
        rankings[years] = sorted(candidates, key=lambda row: (-row["score"], row["code"]))
    return rankings


def build_company_documents(
    stocks: Iterable[dict[str, Any]],
    financials: Iterable[dict[str, Any]],
    dividends: Iterable[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    stock_map = {stock["code"]: stock for stock in stocks if stock.get("code")}
    finance_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    dividend_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in financials:
        if row.get("code") in stock_map and row.get("period"):
            finance_map[row["code"]].append(row)
    for row in annotate_split_adjusted_dividends(_dedupe_dividends(dividends)):
        if row.get("code") in stock_map:
            dividend_map[row["code"]].append(row)
    documents: dict[str, dict[str, Any]] = {}
    for code in sorted(stock_map):
        documents[code] = {
            "stock": stock_map[code],
            "financials": sorted(finance_map[code], key=lambda item: item["period"], reverse=True),
            "dividends": sorted(
                dividend_map[code],
                key=lambda item: (item.get("ex_date") or item.get("notice_date") or "", item.get("assign_period") or ""),
                reverse=True,
            ),
        }
    return documents


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def write_dataset(
    output: Path,
    documents: dict[str, dict[str, Any]],
    generated_at: str,
    rankings: dict[str, dict[int, list[dict[str, Any]]]] | None = None,
    ranking_end_year: int | dict[str, int] | None = None,
    min_market_cap_hkd: float = DEFAULT_MIN_MARKET_CAP_HKD,
    quote_source: str = "push2",
) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    companies_dir = output / "companies"
    rankings_dir = output / "rankings"
    if companies_dir.exists():
        shutil.rmtree(companies_dir)
    if rankings_dir.exists():
        shutil.rmtree(rankings_dir)
    stocks = sorted(
        (documents[code]["stock"] for code in documents),
        key=lambda item: (-float(item.get("market_cap") or 0), item["code"]),
    )
    metadata = {
        "generated_at": generated_at,
        "company_count": len(stocks),
        "stock_connect_count": sum(bool(item.get("stock_connect")) for item in stocks),
        "financial_row_count": sum(len(doc["financials"]) for doc in documents.values()),
        "dividend_row_count": sum(len(doc["dividends"]) for doc in documents.values()),
        "min_market_cap_hkd": min_market_cap_hkd,
        "quote_source": quote_source,
        "source": "东方财富港股公开数据接口",
    }
    _write_json(output / "stocks.json", {"meta": metadata, "stocks": stocks})
    _write_json(output / "meta.json", metadata)
    for code, document in documents.items():
        _write_json(companies_dir / code[:2] / f"{code}.json", {"meta": metadata, **document})
    for kind, by_period in (rankings or {}).items():
        end_year = ranking_end_year.get(kind) if isinstance(ranking_end_year, dict) else ranking_end_year
        for years, rows in by_period.items():
            _write_json(rankings_dir / f"{kind}-{years}.json", {
                "meta": {
                    "generated_at": generated_at,
                    "kind": kind,
                    "years": years,
                    "end_year": end_year,
                    "row_count": len(rows),
                },
                "rows": rows,
            })
    return metadata
