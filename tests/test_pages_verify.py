from __future__ import annotations

import unittest

from hkshare_finance.verify_pages import metadata_matches, verify_deployment


class VerifyPagesTests(unittest.TestCase):
    def test_metadata_matches_checks_required_identity_fields(self) -> None:
        expected = {
            "generated_at": "2026-12-06T00:00:00Z",
            "company_count": 530,
            "financial_row_count": 12000,
            "dividend_row_count": 6000,
        }
        self.assertTrue(metadata_matches(expected, {**expected, "extra": 1}))
        self.assertFalse(metadata_matches(expected, {**expected, "company_count": 529}))

    def test_verify_deployment_retries_until_match(self) -> None:
        expected = {
            "generated_at": "2026-12-06T00:00:00Z",
            "company_count": 530,
            "financial_row_count": 12000,
            "dividend_row_count": 6000,
        }
        calls = 0

        def fetch() -> dict:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("transient")
            if calls == 2:
                return {**expected, "generated_at": "old"}
            return expected

        actual = verify_deployment(expected, fetch=fetch, attempts=3, delay=0.0, sleep=lambda _: None)
        self.assertEqual(actual, expected)
        self.assertEqual(calls, 3)


if __name__ == "__main__":
    unittest.main()
