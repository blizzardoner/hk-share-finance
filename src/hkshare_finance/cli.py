from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .client import EastmoneyHKClient
from .pipeline import (
    DEFAULT_MIN_MARKET_CAP_HKD,
    backfill_balance_and_roe,
    build_company_documents,
    build_dividend_rankings,
    build_peg_rankings,
    build_performance_rankings,
    dedupe_financials,
    dividend_ranking_end_year,
    filter_hk_universe,
    infer_fy_offsets,
    is_rmb_counter,
    merge_live_quotes,
    normalize_dividend,
    normalize_financial,
    normalize_hk_code,
    normalize_stock,
    ranking_end_year,
    write_dataset,
)


UNIVERSE_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR", "ORG_TYPE", "FISCAL_YEAR",
    "REPORT_DATE", "STD_REPORT_DATE", "DATE_TYPE_CODE", "TOTAL_MARKET_CAP",
    "HKSK_MARKET_CAP", "PE_TTM", "PB_TTM", "ISSUED_COMMON_SHARES",
    "HK_COMMON_SHARES", "IS_CNY_CODE",
])

ORG_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR", "ORG_EN_ABBR",
    "BELONG_INDUSTRY", "BELONG_MARKET", "LISTING_DATE", "YEAR_SETTLE_DAY",
    "HK_SHARES", "ORG_TYPE",
])

SECURITY_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR", "SECURITY_TYPE",
    "LISTING_DATE", "BOARD", "YEAR_SETTLE_DAY", "GANGGUTONGBIAODIHU",
    "GANGGUTONGBIAODISHEN",
])

FINANCIAL_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR", "ORG_TYPE",
    "REPORT_DATE", "STD_REPORT_DATE", "DATE_TYPE_CODE", "REPORT_TYPE",
    "FISCAL_YEAR", "OPERATE_INCOME", "OPERATE_INCOME_YOY", "GROSS_PROFIT",
    "HOLDER_PROFIT", "HOLDER_PROFIT_YOY", "BASIC_EPS", "DILUTED_EPS",
    "BPS", "PER_NETCASH_OPERATE", "ROE_AVG", "ROE_YEARLY", "ROIC_YEARLY",
    "ROA", "GROSS_PROFIT_RATIO", "NET_PROFIT_RATIO", "DEBT_ASSET_RATIO",
    "CURRENT_RATIO", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "TOTAL_PARENT_EQUITY",
    "NETCASH_OPERATE", "NETCASH_INVEST", "NETCASH_FINANCE",
    "ISSUED_COMMON_SHARES", "NET_INTEREST_INCOME", "PREMIUM_INCOME", "LOAN_DEPOSIT",
])

DIVIDEND_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "SECURITY_NAME_ABBR", "NOTICE_DATE",
    "ASSIGN_PERIOD", "EX_DIVIDEND_DATE", "RECORD_DATE", "DIVIDEND_DATE",
    "PLAN_EXPLAIN", "ASSIGN_PROGRESS", "IS_DIVIDEND",
])

BALANCE_COLUMNS = ",".join([
    "SECUCODE", "SECURITY_CODE", "REPORT_DATE", "STD_REPORT_DATE",
    "DATE_TYPE_CODE", "STD_ITEM_NAME", "AMOUNT",
])


def _latest_indicator_by_code(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = normalize_hk_code(row.get("SECURITY_CODE"))
        name = str(row.get("SECURITY_NAME_ABBR") or "")
        if not code or is_rmb_counter(code, name, row.get("IS_CNY_CODE")):
            continue
        current = latest.get(code)
        if current is None or str(row.get("REPORT_DATE") or "") > str(current.get("REPORT_DATE") or ""):
            latest[code] = row
    return latest


def run_pipeline(
    output: Path,
    *,
    since: str = "2021-01-01",
    codes: set[str] | None = None,
    min_market_cap_hkd: float = DEFAULT_MIN_MARKET_CAP_HKD,
    min_interval: float = 0.15,
) -> dict[str, Any]:
    client = EastmoneyHKClient(min_interval=min_interval, progress=print)
    as_of = date.today()
    performance_end_year = ranking_end_year(as_of)
    dividend_end_year = dividend_ranking_end_year(as_of)
    performance_start = f"{performance_end_year - 10}-01-01"
    recent_cutoff = f"{as_of.year - 1}-06-30"

    if codes:
        normalized_codes = sorted({normalize_hk_code(code) for code in codes if code})
        secucodes = [f"{code}.HK" for code in normalized_codes]
        discovery_raw = client.fetch_batched(
            report_name="RPT_HKF10_FN_MAININDICATOR",
            columns=UNIVERSE_COLUMNS,
            secucodes=secucodes,
            batch_size=40,
            extra_filter=f"(REPORT_DATE>='{recent_cutoff}')",
            sort_columns="REPORT_DATE",
            sort_types="-1",
            label="指定港股目录",
        )
        effective_floor = 0.0
    else:
        # 5% discovery buffer so stocks crossing HK$10B on live quotes are not missed
        discovery_floor = int(min_market_cap_hkd * 0.95)
        discovery_raw = client.fetch_pages(
            client.SECURITIES_URL,
            {
                "reportName": "RPT_HKF10_FN_MAININDICATOR",
                "columns": UNIVERSE_COLUMNS,
                "filter": f"(TOTAL_MARKET_CAP>={discovery_floor})(REPORT_DATE>='{recent_cutoff}')",
                "sortColumns": "TOTAL_MARKET_CAP,REPORT_DATE",
                "sortTypes": "-1,-1",
                "pageSize": 500,
                "source": "F10",
                "client": "PC",
            },
            label="港股百亿市值候选目录",
        )
        effective_floor = min_market_cap_hkd

    latest_indicators = _latest_indicator_by_code(discovery_raw)
    if not latest_indicators:
        raise RuntimeError("未找到符合条件的港股公司")

    candidate_secucodes = [f"{code}.HK" for code in sorted(latest_indicators)]
    org_rows = client.fetch_batched(
        report_name="RPT_HKF10_INFO_ORGPROFILE",
        columns=ORG_COLUMNS,
        secucodes=candidate_secucodes,
        batch_size=50,
        label="港股公司资料",
        allow_empty=True,
    )
    sec_rows = client.fetch_batched(
        report_name="RPT_HKF10_INFO_SECURITYINFO",
        columns=SECURITY_COLUMNS,
        secucodes=candidate_secucodes,
        batch_size=50,
        label="港股证券资料",
        allow_empty=True,
    )
    org_map = {normalize_hk_code(row.get("SECURITY_CODE")): row for row in org_rows if row.get("SECURITY_CODE")}
    sec_map = {normalize_hk_code(row.get("SECURITY_CODE")): row for row in sec_rows if row.get("SECURITY_CODE")}

    stocks = [
        normalize_stock(
            indicator=indicator,
            org=org_map.get(code),
            sec=sec_map.get(code),
        )
        for code, indicator in sorted(latest_indicators.items())
    ]

    quote_source = "push2"
    try:
        live_quotes = client.fetch_live_quotes([stock["code"] for stock in stocks])
        if live_quotes:
            stocks = merge_live_quotes(stocks, live_quotes)
        else:
            quote_source = "datacenter"
    except Exception as error:
        print(f"实时行情接口暂不可用，回退至 F10 最新市值口径: {error}")
        quote_source = "datacenter"

    stocks = filter_hk_universe(stocks, min_market_cap=effective_floor)
    if not stocks:
        raise RuntimeError("过滤后港股公司目录为空")
    print(f"符合市值门槛港股公司: {len(stocks)} 家（门槛 {effective_floor / 1e8:.0f} 亿港元，行情来源 {quote_source}）")

    selected_secucodes = [stock["secucode"] for stock in stocks]
    all_financial_raw = client.fetch_batched(
        report_name="RPT_HKF10_FN_MAININDICATOR",
        columns=FINANCIAL_COLUMNS,
        secucodes=selected_secucodes,
        batch_size=25,
        extra_filter=f"(STD_REPORT_DATE>='{performance_start}')",
        sort_columns="REPORT_DATE,SECURITY_CODE",
        sort_types="-1,1",
        label="港股主要财务指标",
    )
    all_financials = dedupe_financials(normalize_financial(row) for row in all_financial_raw)

    # Enrich the handful of financial stocks (e.g. HSBC, HKEX, Standard Chartered) missing balance/ROE in MAININDICATOR
    missing_balance_codes = sorted({
        row["code"]
        for row in all_financials
        if row.get("is_annual") and (row.get("assets") is None or row.get("roe") is None)
    })
    if missing_balance_codes:
        print(f"补充资产负债与ROE: {len(missing_balance_codes)} 家公司")
        balance_raw = client.fetch_batched(
            report_name="RPT_HKF10_FN_BALANCE_PC",
            columns=BALANCE_COLUMNS,
            secucodes=[f"{code}.HK" for code in missing_balance_codes],
            batch_size=10,
            extra_filter=f"(DATE_TYPE_CODE=\"001\")(STD_REPORT_DATE>='{performance_start}')",
            label="港股资产负债补全",
            allow_empty=True,
        )
        all_financials = backfill_balance_and_roe(all_financials, balance_raw)

    dividend_raw = client.fetch_batched(
        report_name="RPT_HKF10_INFO_DIVIDEND",
        columns=DIVIDEND_COLUMNS,
        secucodes=selected_secucodes,
        batch_size=30,
        sort_columns="EX_DIVIDEND_DATE,SECURITY_CODE",
        sort_types="-1,1",
        label="港股分红记录",
        allow_empty=True,
    )
    dividends = [normalize_dividend(row) for row in dividend_raw]

    annual_financials = [row for row in all_financials if row.get("is_annual")]
    display_financials = [
        row for row in all_financials
        if (row.get("period") or "") >= since or (row.get("std_period") or "") >= since
    ]
    fy_offsets = infer_fy_offsets(annual_financials)

    documents = build_company_documents(stocks, display_financials, dividends)
    rankings = {
        "dividend": build_dividend_rankings(stocks, dividends, dividend_end_year, fy_offsets=fy_offsets),
        "peg": build_peg_rankings(stocks, annual_financials, performance_end_year),
        "performance": build_performance_rankings(stocks, annual_financials, performance_end_year),
    }
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return write_dataset(
        output,
        documents,
        generated_at,
        rankings=rankings,
        ranking_end_year={
            "dividend": dividend_end_year,
            "peg": performance_end_year,
            "performance": performance_end_year,
        },
        min_market_cap_hkd=effective_floor,
        quote_source=quote_source,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="抓取东方财富港股（总市值≥100亿港元）财务与分红数据，生成静态分片")
    parser.add_argument("--output", default="public/data", help="输出目录")
    parser.add_argument("--since", default="2021-01-01", help="公司详情财务展示起始日期")
    parser.add_argument("--codes", default="", help="仅抓取逗号分隔的港股代码（如 00700,00005,09988），用于本地验收")
    parser.add_argument("--min-market-cap", type=float, default=DEFAULT_MIN_MARKET_CAP_HKD, help="总市值门槛（港元），默认100亿")
    parser.add_argument("--min-interval", type=float, default=0.15, help="请求最小间隔秒数")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    codes = {normalize_hk_code(code) for code in args.codes.split(",") if code.strip()} or None
    result = run_pipeline(
        Path(args.output),
        since=args.since,
        codes=codes,
        min_market_cap_hkd=args.min_market_cap,
        min_interval=args.min_interval,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
