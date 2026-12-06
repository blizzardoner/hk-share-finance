from __future__ import annotations

import unittest
from typing import Any

from hkshare_finance.client import EastmoneyHKClient, _in_filter


class StubClient(EastmoneyHKClient):
    def __init__(self, handler: Any) -> None:
        super().__init__(min_interval=0.0, retries=1)
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _request(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((url, dict(params)))
        return self._handler(url, params)


class ClientTests(unittest.TestCase):
    def test_in_filter_builds_quoted_clause(self) -> None:
        self.assertEqual(_in_filter("SECUCODE", ["00700.HK", "09988.HK"]), '(SECUCODE in ("00700.HK","09988.HK"))')

    def test_fetch_pages_walks_all_pages_and_fails_on_short_count(self) -> None:
        def ok_handler(url: str, params: dict[str, Any]) -> dict[str, Any]:
            page = params["pageNumber"]
            return {
                "success": True,
                "result": {
                    "pages": 2,
                    "count": 3,
                    "data": [{"id": 1}, {"id": 2}] if page == 1 else [{"id": 3}],
                },
            }

        client = StubClient(ok_handler)
        rows = client.fetch_pages(client.SECURITIES_URL, {"reportName": "TEST"}, "test")
        self.assertEqual([r["id"] for r in rows], [1, 2, 3])
        self.assertEqual(len(client.calls), 2)

        def short_handler(url: str, params: dict[str, Any]) -> dict[str, Any]:
            return {"success": True, "result": {"pages": 1, "count": 5, "data": [{"id": 1}]}}

        bad_client = StubClient(short_handler)
        with self.assertRaisesRegex(RuntimeError, "分页不完整"):
            bad_client.fetch_pages(bad_client.SECURITIES_URL, {"reportName": "TEST"}, "short")

    def test_fetch_live_quotes_chunks_by_100_and_prefixes_market_116(self) -> None:
        codes = [str(i).zfill(5) for i in range(1, 126)]

        def quote_handler(url: str, params: dict[str, Any]) -> dict[str, Any]:
            secids = params["secids"].split(",")
            return {
                "data": {
                    "diff": [
                        {"f12": item.split(".")[1], "f2": 10.0, "f20": 2e10}
                        for item in secids
                    ]
                }
            }

        client = StubClient(quote_handler)
        rows = client.fetch_live_quotes(codes)
        self.assertEqual(len(rows), 125)
        self.assertEqual(len(client.calls), 2)
        self.assertTrue(client.calls[0][1]["secids"].startswith("116.00001,"))

    def test_fetch_batched_splits_secucodes_and_combines_extra_filter(self) -> None:
        def handler(url: str, params: dict[str, Any]) -> dict[str, Any]:
            return {"success": True, "result": {"pages": 1, "count": 1, "data": [{"filter": params["filter"]}]}}

        client = StubClient(handler)
        rows = client.fetch_batched(
            report_name="RPT_HKF10_INFO_ORGPROFILE",
            columns="SECUCODE",
            secucodes=["00700.HK", "09988.HK", "00005.HK"],
            batch_size=2,
            extra_filter="(REPORT_DATE>='2021-01-01')",
            label="org",
        )
        self.assertEqual(len(rows), 2)
        self.assertIn('(SECUCODE in ("00700.HK","09988.HK"))', rows[0]["filter"])
        self.assertIn("(REPORT_DATE>='2021-01-01')", rows[0]["filter"])


if __name__ == "__main__":
    unittest.main()
