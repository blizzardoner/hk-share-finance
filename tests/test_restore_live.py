from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hkshare_finance.restore_live import build_live_data_paths, restore_live_data


class RestoreLiveTests(unittest.TestCase):
    def test_build_live_data_paths_validates_5_digit_hk_codes(self) -> None:
        paths = build_live_data_paths(["00700", "09988", "../evil", "123"])
        self.assertIn("meta.json", paths)
        self.assertIn("stocks.json", paths)
        self.assertIn("companies/00/00700.json", paths)
        self.assertIn("companies/09/09988.json", paths)
        self.assertIn("rankings/peg-10.json", paths)
        self.assertFalse(any("evil" in p or "123" in p for p in paths))

    def test_restore_live_data_writes_all_files_atomically(self) -> None:
        payloads: dict[str, bytes] = {
            "meta.json": json.dumps({"generated_at": "2026-12-06T00:00:00Z", "company_count": 1}).encode(),
            "stocks.json": json.dumps({"stocks": [{"code": "00700"}]}).encode(),
            "companies/00/00700.json": b'{"stock":{"code":"00700"}}',
        }
        for kind in ("dividend", "performance", "peg"):
            for years in (1, 3, 5, 10):
                payloads[f"rankings/{kind}-{years}.json"] = b'{"rows":[]}'

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "data"
            result = restore_live_data("https://example.test/data", out, fetch=lambda p: payloads[p], workers=2)
            self.assertEqual(result["company_count"], 1)
            self.assertTrue((out / "companies" / "00" / "00700.json").is_file())
            self.assertTrue((out / "rankings" / "dividend-3.json").is_file())


if __name__ == "__main__":
    unittest.main()
