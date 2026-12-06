from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from hkshare_finance.pipeline import (
    DEFAULT_MIN_MARKET_CAP_HKD,
    backfill_balance_and_roe,
    build_company_documents,
    build_dividend_rankings,
    build_peg_rankings,
    build_performance_rankings,
    dedupe_financials,
    dividend_ranking_end_year,
    filter_hk_universe,
    merge_live_quotes,
    normalize_dividend,
    normalize_financial,
    normalize_stock,
    parse_hk_dividend_plan,
    ranking_end_year,
    write_dataset,
)


class ParseHKDividendPlanTests(unittest.TestCase):
    def test_parses_direct_hkd_and_scrip_option(self) -> None:
        direct = parse_hk_dividend_plan("每股派港币5.3元")
        self.assertAlmostEqual(direct["cash_hkd"], 5.3)
        self.assertEqual(direct["declared_currency"], "HKD")
        self.assertAlmostEqual(direct["declared_cash"], 5.3)
        self.assertFalse(direct["is_specie"])
        self.assertAlmostEqual(direct["share_multiplier"], 1.0)

        scrip = parse_hk_dividend_plan("每股派港币0.43元(可选择以股代息)")
        self.assertAlmostEqual(scrip["cash_hkd"], 0.43)
        self.assertFalse(scrip["is_specie"])

    def test_parses_foreign_currency_with_hkd_equivalent(self) -> None:
        usd = parse_hk_dividend_plan("每股派美元0.1元(相当于港币0.784812元(计算值))")
        self.assertAlmostEqual(usd["cash_hkd"], 0.784812)
        self.assertEqual(usd["declared_currency"], "USD")
        self.assertAlmostEqual(usd["declared_cash"], 0.1)
        self.assertFalse(usd["is_specie"])

        cny = parse_hk_dividend_plan("每股派人民币0.1689元(相当于港币0.19441元)")
        self.assertAlmostEqual(cny["cash_hkd"], 0.19441)
        self.assertEqual(cny["declared_currency"], "CNY")
        self.assertAlmostEqual(cny["declared_cash"], 0.1689)

        cad = parse_hk_dividend_plan("每股派加拿大元0.485元(相当于港币2.663911元)")
        self.assertAlmostEqual(cad["cash_hkd"], 2.663911)
        self.assertEqual(cad["declared_currency"], "CAD")

    def test_parses_eastmoney_spacing_unit_and_calc_variants(self) -> None:
        cases = [
            ("每股派人民币0.62元(相当于港币0.707157港元)", 0.707157),
            ("每股派人民币0.75元(相当于港币 0.8555198元)", 0.8555198),
            ("每股派人民币0.085元(相当于港币0.09311293)", 0.09311293),
            ("每股派人民币0.16元(相当于计算值港币0.182794元)", 0.182794),
            ("每股派人民币0.18元(相当于计算值0.207632港元)", 0.207632),
            ("每股派人民币0.27元(按人民币0.847386元兑1.00港元)(相当于0.318627(计算值))", 0.318627),
            ("每股派0.13美元(相当于港币1.0076元)(可选择以股代息)", 1.0076),
            ("每股派人民币1.3元(相当于港币1.4267),每10股派送3股", 1.4267),
        ]
        for plan, expected_hkd in cases:
            parsed = parse_hk_dividend_plan(plan)
            self.assertAlmostEqual(parsed["cash_hkd"], expected_hkd, places=6, msg=plan)
            self.assertFalse(parsed["is_specie"], msg=plan)
        self.assertAlmostEqual(parse_hk_dividend_plan(cases[-1][0])["share_multiplier"], 1.3)

    def test_parses_cash_plus_bonus_and_transfer_shares(self) -> None:
        byd = parse_hk_dividend_plan("每股派人民币3.974元(相当于港币4.33596元),每10股派送8股,每10股转12股")
        self.assertAlmostEqual(byd["cash_hkd"], 4.33596)
        self.assertAlmostEqual(byd["share_multiplier"], 3.0)
        self.assertFalse(byd["is_specie"])

        bonus_only = parse_hk_dividend_plan("每10股转20股")
        self.assertIsNone(bonus_only["cash_hkd"])
        self.assertAlmostEqual(bonus_only["share_multiplier"], 3.0)

        non_ten = parse_hk_dividend_plan("每股派人民币0.3元(相当于港币0.346472元),每2股派送3股")
        self.assertAlmostEqual(non_ten["cash_hkd"], 0.346472)
        self.assertAlmostEqual(non_ten["share_multiplier"], 2.5)

        split = parse_hk_dividend_plan("1拆5")
        self.assertIsNone(split["cash_hkd"])
        self.assertAlmostEqual(split["share_multiplier"], 5.0)

        consol = parse_hk_dividend_plan("10合1")
        self.assertIsNone(consol["cash_hkd"])
        self.assertAlmostEqual(consol["share_multiplier"], 0.1)

    def test_excludes_in_specie_distributions_from_cash_dividend(self) -> None:
        meituan = parse_hk_dividend_plan("特殊说明:每10股分派1股美团B类普通股股份(相当于每股派18.13港元)")
        self.assertIsNone(meituan["cash_hkd"])
        self.assertTrue(meituan["is_specie"])
        self.assertAlmostEqual(meituan["share_multiplier"], 1.0)

        reit = parse_hk_dividend_plan("每持有1000股股份获分派越秀房地产投资信托基金122个基金单位")
        self.assertIsNone(reit["cash_hkd"])
        self.assertTrue(reit["is_specie"])

    def test_extracts_iso_date_from_prefixed_pay_date(self) -> None:
        div = normalize_dividend({
            "SECURITY_CODE": "01211",
            "ASSIGN_PERIOD": "2024末期",
            "EX_DIVIDEND_DATE": "2025-06-10 00:00:00",
            "DIVIDEND_DATE": "现金：2025-07-29 红股：2025-07-29",
            "ASSIGN_PROGRESS": "实施分配",
            "PLAN_EXPLAIN": "每股派人民币3.974元(相当于港币4.33596元)",
        })
        self.assertEqual(div["pay_date"], "2025-07-29")


class UniverseAndNormalizationTests(unittest.TestCase):
    def test_filters_rmb_counters_and_enforces_10b_hkd_floor(self) -> None:
        stocks = [
            normalize_stock(
                indicator={
                    "SECURITY_CODE": "00700",
                    "SECUCODE": "00700.HK",
                    "SECURITY_NAME_ABBR": "腾讯控股",
                    "TOTAL_MARKET_CAP": 3_039_882_641_681.6,
                    "HKSK_MARKET_CAP": 3_039_882_641_681.6,
                    "PE_TTM": 11.11,
                    "PB_TTM": 2.15,
                    "ISSUED_COMMON_SHARES": 9_090_558_139,
                    "HK_COMMON_SHARES": 9_090_558_139,
                    "IS_CNY_CODE": 0,
                    "FISCAL_YEAR": "12-31",
                    "ORG_TYPE": "一般企业",
                },
                org={"BELONG_INDUSTRY": "软件服务", "ORG_EN_ABBR": "Tencent Holdings Limited", "LISTING_DATE": "2004-06-16 00:00:00"},
                sec={"BOARD": "主板", "SECURITY_TYPE": "非H股", "GANGGUTONGBIAODIHU": "是", "GANGGUTONGBIAODISHEN": "是"},
            ),
            normalize_stock(
                indicator={
                    "SECURITY_CODE": "80700",
                    "SECUCODE": "80700.HK",
                    "SECURITY_NAME_ABBR": "腾讯控股-R",
                    "TOTAL_MARKET_CAP": 2_590_809_069_615,
                    "ISSUED_COMMON_SHARES": 9_090_558_139,
                    "IS_CNY_CODE": 1,
                },
            ),
            normalize_stock(
                indicator={
                    "SECURITY_CODE": "01234",
                    "SECUCODE": "01234.HK",
                    "SECURITY_NAME_ABBR": "小盘公司",
                    "TOTAL_MARKET_CAP": 9_999_999_999,
                    "ISSUED_COMMON_SHARES": 1_000_000_000,
                    "IS_CNY_CODE": 0,
                },
            ),
        ]
        filtered = filter_hk_universe(stocks, min_market_cap=DEFAULT_MIN_MARKET_CAP_HKD)
        self.assertEqual([s["code"] for s in filtered], ["00700"])
        self.assertTrue(filtered[0]["stock_connect"])
        self.assertAlmostEqual(filtered[0]["price"], 3_039_882_641_681.6 / 9_090_558_139, places=3)

    def test_merge_live_quotes_updates_price_and_market_cap(self) -> None:
        stock = normalize_stock(
            indicator={
                "SECURITY_CODE": "01398",
                "SECUCODE": "01398.HK",
                "SECURITY_NAME_ABBR": "工商银行",
                "TOTAL_MARKET_CAP": 2_730_000_000_000,
                "HKSK_MARKET_CAP": 664_000_000_000,
                "PE_TTM": 6.13,
                "ISSUED_COMMON_SHARES": 356_406_257_089,
                "HK_COMMON_SHARES": 86_794_044_550,
                "IS_CNY_CODE": 0,
            }
        )
        merged = merge_live_quotes([stock], [{
            "f12": "01398", "f2": 7.775, "f3": 0.06, "f9": 6.22, "f115": 6.22,
            "f20": 2_771_058_648_867, "f21": 674_823_696_376, "f38": 356_406_257_089, "f39": 86_794_044_550,
        }])
        self.assertAlmostEqual(merged[0]["price"], 7.775)
        self.assertAlmostEqual(merged[0]["change_pct"], 0.06)
        self.assertAlmostEqual(merged[0]["pe_ratio"], 6.22)
        self.assertAlmostEqual(merged[0]["market_cap"], 2_771_058_648_867)
        self.assertAlmostEqual(merged[0]["hk_market_cap"], 674_823_696_376)

    def test_backfill_balance_and_roe_computes_missing_bank_metrics(self) -> None:
        fin_2024 = normalize_financial({
            "SECURITY_CODE": "00388",
            "REPORT_DATE": "2024-12-31 00:00:00",
            "STD_REPORT_DATE": "2024-12-31 00:00:00",
            "DATE_TYPE_CODE": "001",
            "REPORT_TYPE": "2024年年报",
            "OPERATE_INCOME": 22_000_000_000,
            "HOLDER_PROFIT": 13_000_000_000,
            "ROE_AVG": None,
            "TOTAL_ASSETS": None,
            "TOTAL_LIABILITIES": None,
            "TOTAL_PARENT_EQUITY": None,
        })
        fin_2025 = normalize_financial({
            "SECURITY_CODE": "00388",
            "REPORT_DATE": "2025-12-31 00:00:00",
            "STD_REPORT_DATE": "2025-12-31 00:00:00",
            "DATE_TYPE_CODE": "001",
            "REPORT_TYPE": "2025年年报",
            "OPERATE_INCOME": 26_000_000_000,
            "HOLDER_PROFIT": 16_000_000_000,
            "ROE_AVG": None,
            "TOTAL_ASSETS": None,
            "TOTAL_LIABILITIES": None,
            "TOTAL_PARENT_EQUITY": None,
        })
        balance_rows = [
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2024-12-31 00:00:00", "STD_ITEM_NAME": "总资产", "AMOUNT": 350_000_000_000},
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2024-12-31 00:00:00", "STD_ITEM_NAME": "总负债", "AMOUNT": 300_000_000_000},
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2024-12-31 00:00:00", "STD_ITEM_NAME": "归属于母公司股东权益", "AMOUNT": 49_000_000_000},
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2025-12-31 00:00:00", "STD_ITEM_NAME": "总资产", "AMOUNT": 520_000_000_000},
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2025-12-31 00:00:00", "STD_ITEM_NAME": "总负债", "AMOUNT": 468_000_000_000},
            {"SECURITY_CODE": "00388", "REPORT_DATE": "2025-12-31 00:00:00", "STD_ITEM_NAME": "归属于母公司股东权益", "AMOUNT": 51_000_000_000},
        ]
        enriched = backfill_balance_and_roe([fin_2024, fin_2025], balance_rows)
        by_period = {row["period"]: row for row in enriched}
        self.assertEqual(by_period["2025-12-31"]["assets"], 520_000_000_000)
        self.assertAlmostEqual(by_period["2025-12-31"]["debt_ratio"], 90.0)
        # avg equity = (49B + 51B)/2 = 50B; profit = 16B -> ROE = 32.0%
        self.assertAlmostEqual(by_period["2025-12-31"]["roe"], 32.0)


class RankingTests(unittest.TestCase):
    def test_dividend_ranking_handles_splits_specie_non_dec_fy_and_semiannual_shifts(self) -> None:
        stocks = [
            {"code": "01211", "price": 54.75, "market_cap": 500e9, "listing_date": "2002-07-31", "fiscal_year_end": "12-31"},
            {"code": "00700", "price": 334.4, "market_cap": 3000e9, "listing_date": "2004-06-16", "fiscal_year_end": "12-31"},
            {"code": "00016", "price": 100.0, "market_cap": 290e9, "listing_date": "1972-09-08", "fiscal_year_end": "06-30"},
            {"code": "01398", "price": 7.775, "market_cap": 2700e9, "listing_date": "2006-10-27", "fiscal_year_end": "12-31"},
        ]
        dividends = [
            # BYD: 2024 final had 10送8转12 (3x split) on 2025-06-10; 2025 final is post-split
            normalize_dividend({
                "SECURITY_CODE": "01211", "ASSIGN_PERIOD": "2025末期",
                "EX_DIVIDEND_DATE": "2026-06-11", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币0.358元(相当于港币0.41141元)",
            }),
            normalize_dividend({
                "SECURITY_CODE": "01211", "ASSIGN_PERIOD": "2024末期",
                "EX_DIVIDEND_DATE": "2025-06-10", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币3.974元(相当于港币4.33596元),每10股派送8股,每10股转12股",
            }),
            normalize_dividend({
                "SECURITY_CODE": "01211", "ASSIGN_PERIOD": "2023末期",
                "EX_DIVIDEND_DATE": "2024-06-11", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币3.098元(相当于港币3.40609元)",
            }),
            # Tencent: regular cash + Meituan in-specie (must be excluded) + unimplemented future plan (excluded)
            normalize_dividend({
                "SECURITY_CODE": "00700", "ASSIGN_PERIOD": "2025末期",
                "EX_DIVIDEND_DATE": "2026-05-15", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派港币5.3元",
            }),
            normalize_dividend({
                "SECURITY_CODE": "00700", "ASSIGN_PERIOD": "2024末期",
                "EX_DIVIDEND_DATE": "2025-05-16", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派港币4.5元",
            }),
            normalize_dividend({
                "SECURITY_CODE": "00700", "ASSIGN_PERIOD": "2023末期",
                "EX_DIVIDEND_DATE": "2024-05-17", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派港币3.4元",
            }),
            normalize_dividend({
                "SECURITY_CODE": "00700", "ASSIGN_PERIOD": "特别分配",
                "EX_DIVIDEND_DATE": "2023-01-05", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "特殊说明:每10股分派1股美团B类普通股股份(相当于每股派18.13港元)",
            }),
            # SHK (6-30 FY -> fy_offset=1): 2026中期 + 2026末期 belong to std year 2025
            normalize_dividend({
                "SECURITY_CODE": "00016", "ASSIGN_PERIOD": "2026末期",
                "EX_DIVIDEND_DATE": "2026-11-10", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派港币3.0元",
            }),
            normalize_dividend({
                "SECURITY_CODE": "00016", "ASSIGN_PERIOD": "2026中期",
                "EX_DIVIDEND_DATE": "2026-03-11", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派港币1.0元",
            }),
            # ICBC: 2024中期 went ex Jan 2025, 2025中期 went ex Dec 2025, 2025末期 went ex May 2026
            # Standard year 2025 must only count 2025中期 + 2025末期 (not 2024中期!)
            normalize_dividend({
                "SECURITY_CODE": "01398", "ASSIGN_PERIOD": "2024中期",
                "EX_DIVIDEND_DATE": "2025-01-02", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币0.1434元(相当于港币0.155291元)",
            }),
            normalize_dividend({
                "SECURITY_CODE": "01398", "ASSIGN_PERIOD": "2025中期",
                "EX_DIVIDEND_DATE": "2025-12-04", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币0.1414元(相当于港币0.15575元)",
            }),
            normalize_dividend({
                "SECURITY_CODE": "01398", "ASSIGN_PERIOD": "2025末期",
                "EX_DIVIDEND_DATE": "2026-05-04", "ASSIGN_PROGRESS": "实施分配",
                "PLAN_EXPLAIN": "每股派人民币0.1689元(相当于港币0.19441元)",
            }),
        ]
        fy_offsets = {"01211": 0, "00700": 0, "00016": 1, "01398": 0}
        rankings = build_dividend_rankings(stocks, dividends, end_year=2025, periods=(1, 3), fy_offsets=fy_offsets)

        one_year = {row["code"]: row for row in rankings[1]}
        # SHK 2025 std year = 3.0 + 1.0 = 4.0 / 100.0 = 4.0%
        self.assertAlmostEqual(one_year["00016"]["yield"], 4.0, places=4)
        # ICBC 2025 std year = (0.15575 + 0.19441) / 7.775 * 100 = 4.50366%
        self.assertAlmostEqual(one_year["01398"]["yield"], (0.15575 + 0.19441) / 7.775 * 100, places=4)
        # Tencent 2025 std year = 5.3 / 334.4 * 100
        self.assertAlmostEqual(one_year["00700"]["yield"], 5.3 / 334.4 * 100, places=4)

        three_year = {row["code"]: row for row in rankings[3]}
        # BYD 3y adjusted DPS = 0.41141 + 4.33596/3 + 3.40609/3 = 2.9920933
        expected_byd_3y = (0.41141 + 4.33596 / 3 + 3.40609 / 3) / 3 / 54.75 * 100
        self.assertAlmostEqual(three_year["01211"]["yield"], expected_byd_3y, places=4)
        # Tencent 3y = (5.3 + 4.5 + 3.4) / 3 / 334.4 * 100 (no Meituan specie!)
        self.assertAlmostEqual(three_year["00700"]["yield"], (5.3 + 4.5 + 3.4) / 3 / 334.4 * 100, places=4)

    def test_peg_and_performance_rankings_use_standardized_years_and_explain_invalids(self) -> None:
        stocks = [
            {"code": "00700", "pe_ratio": 12.0, "market_cap": 3000e9, "listing_date": "2004-06-16"},
            {"code": "09988", "pe_ratio": 15.0, "market_cap": 1600e9, "listing_date": "2019-11-26"},
            {"code": "01810", "pe_ratio": -5.0, "market_cap": 800e9, "listing_date": "2018-07-09"},
        ]
        annuals = [
            # Tencent: 2022->2025 profit 100 -> 125 -> 160 -> 200 (1y = 25%, 3y CAGR = 25.99%)
            {"code": "00700", "period": "2022-12-31", "std_period": "2022-12-31", "is_annual": True, "revenue": 500, "net_profit": 100, "roe": 15.0},
            {"code": "00700", "period": "2023-12-31", "std_period": "2023-12-31", "is_annual": True, "revenue": 550, "net_profit": 125, "roe": 18.0},
            {"code": "00700", "period": "2024-12-31", "std_period": "2024-12-31", "is_annual": True, "revenue": 660, "net_profit": 160, "roe": 21.0},
            {"code": "00700", "period": "2025-12-31", "std_period": "2025-12-31", "is_annual": True, "revenue": 750, "net_profit": 200, "roe": 22.0},
            # Alibaba (March FY): 2025-03-31 -> std 2024, 2026-03-31 -> std 2025, profit 100 -> 150 (1y = 50%, PEG = 15/50 = 0.3)
            {"code": "09988", "period": "2025-03-31", "std_period": "2024-12-31", "is_annual": True, "revenue": 900, "net_profit": 100, "roe": 10.0},
            {"code": "09988", "period": "2026-03-31", "std_period": "2025-12-31", "is_annual": True, "revenue": 1000, "net_profit": 150, "roe": 12.0},
            # Xiaomi: negative PE
            {"code": "01810", "period": "2024-12-31", "std_period": "2024-12-31", "is_annual": True, "revenue": 300, "net_profit": 20, "roe": 12.0},
            {"code": "01810", "period": "2025-12-31", "std_period": "2025-12-31", "is_annual": True, "revenue": 400, "net_profit": 30, "roe": 15.0},
        ]
        peg = build_peg_rankings(stocks, annuals, end_year=2025, periods=(1, 3))
        self.assertEqual([row["code"] for row in peg[1]], ["09988", "00700", "01810"])
        self.assertAlmostEqual(peg[1][0]["peg"], 0.3, places=4)
        self.assertAlmostEqual(peg[1][1]["peg"], 12.0 / 25.0, places=4)
        self.assertIsNone(peg[1][2]["peg"])
        self.assertEqual(peg[1][2]["invalid_reason"], "市盈率(TTM)非正")

        # 3y: Alibaba is missing 2022/2023 annuals -> invalid reason explains missing year
        peg3 = {row["code"]: row for row in peg[3]}
        self.assertIsNotNone(peg3["00700"]["peg"])
        self.assertIsNone(peg3["09988"]["peg"])
        self.assertIn("缺少", peg3["09988"]["invalid_reason"])

        perf = build_performance_rankings(stocks, annuals, end_year=2025, periods=(1,))
        self.assertEqual(len(perf[1]), 3)
        self.assertTrue(all(0 <= row["score"] <= 100 for row in perf[1]))

    def test_ranking_end_year_boundaries_and_write_dataset(self) -> None:
        self.assertEqual(ranking_end_year(date(2026, 4, 30)), 2024)
        self.assertEqual(ranking_end_year(date(2026, 5, 1)), 2025)
        self.assertEqual(dividend_ranking_end_year(date(2026, 8, 31)), 2024)
        self.assertEqual(dividend_ranking_end_year(date(2026, 9, 1)), 2025)

        docs = build_company_documents(
            [{"code": "00700", "secucode": "00700.HK", "name": "腾讯控股", "market_cap": 3e12}],
            dedupe_financials([{"code": "00700", "period": "2025-12-31", "std_period": "2025-12-31", "is_annual": True}]),
            [{"code": "00700", "assign_period": "2025末期", "ex_date": "2026-05-15", "cash_hkd": 5.3}],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            stale = root / "companies" / "99" / "99999.json"
            stale.parent.mkdir(parents=True)
            stale.write_text("{}", encoding="utf-8")
            meta = write_dataset(
                root, docs, "2026-12-06T00:00:00Z",
                rankings={"peg": {1: [{"code": "00700", "peg": 0.5}]}},
                ranking_end_year={"peg": 2025},
                min_market_cap_hkd=DEFAULT_MIN_MARKET_CAP_HKD,
            )
            self.assertFalse(stale.exists())
            self.assertEqual(meta["company_count"], 1)
            self.assertEqual(meta["min_market_cap_hkd"], DEFAULT_MIN_MARKET_CAP_HKD)
            self.assertTrue((root / "companies" / "00" / "00700.json").is_file())
            ranking_payload = json.loads((root / "rankings" / "peg-1.json").read_text(encoding="utf-8"))
            self.assertEqual(ranking_payload["meta"]["end_year"], 2025)


if __name__ == "__main__":
    unittest.main()
