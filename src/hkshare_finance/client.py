from __future__ import annotations

import json
import random
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Sequence


Progress = Callable[[str], None]


def _in_filter(column: str, values: Sequence[str]) -> str:
    quoted = ",".join(f'"{value}"' for value in values)
    return f"({column} in ({quoted}))"


def _quote_rows(payload: dict[str, Any], label: str) -> list[dict[str, Any]]:
    data = payload.get("data")
    rows = data.get("diff") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError(f"东方财富{label}返回无效")
    return rows


class EastmoneyHKClient:
    SECURITIES_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
    SELECTED_STOCK_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
    SELECTED_STOCK_URLS = (
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        "https://82.push2.eastmoney.com/api/qt/ulist.np/get",
        "https://28.push2.eastmoney.com/api/qt/ulist.np/get",
    )

    def __init__(
        self,
        min_interval: float = 0.15,
        timeout: float = 35.0,
        retries: int = 4,
        progress: Progress | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.progress = progress or (lambda _: None)
        self._last_request = 0.0

    def _request(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        query = urllib.parse.urlencode(params)
        request = urllib.request.Request(
            f"{url}?{query}",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 HKShareFinance/0.1",
                "Referer": "https://emweb.securities.eastmoney.com/",
                "Accept": "application/json,text/plain,*/*",
            },
        )
        for attempt in range(1, self.retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read().decode("utf-8-sig")
                self._last_request = time.monotonic()
                return json.loads(body)
            except Exception:
                if attempt >= self.retries:
                    raise
                time.sleep(min(8.0, (2 ** (attempt - 1)) + random.random()))
        raise RuntimeError("unreachable")

    def fetch_pages(
        self,
        url: str,
        params: dict[str, Any],
        label: str = "dataset",
        *,
        allow_empty: bool = False,
    ) -> list[dict[str, Any]]:
        base = dict(params)
        base.setdefault("pageSize", 500)
        base["pageNumber"] = 1
        first = self._request(url, base)
        if not first.get("success"):
            if allow_empty and (first.get("code") == 9201 or "返回数据为空" in str(first.get("message") or "")):
                return []
            raise RuntimeError(first.get("message") or f"Eastmoney {label} request failed")
        result = first.get("result") or {}
        rows = list(result.get("data") or [])
        pages = int(result.get("pages") or 1)
        expected_count = result.get("count")
        self.progress(f"{label}: 1/{pages} · {len(rows)} rows")
        for page in range(2, pages + 1):
            current = dict(base)
            current["pageNumber"] = page
            payload = self._request(url, current)
            if not payload.get("success"):
                raise RuntimeError(payload.get("message") or f"Eastmoney {label} page {page} failed")
            rows.extend((payload.get("result") or {}).get("data") or [])
            if page == pages or page % 5 == 0:
                self.progress(f"{label}: {page}/{pages} · {len(rows)} rows")
        if isinstance(expected_count, int) and expected_count > len(rows):
            raise RuntimeError(f"{label} 分页不完整: 预期 {expected_count}，实际 {len(rows)}")
        return rows

    def fetch_batched(
        self,
        *,
        report_name: str,
        columns: str,
        secucodes: Sequence[str],
        batch_size: int = 40,
        extra_filter: str = "",
        sort_columns: str | None = None,
        sort_types: str | None = None,
        label: str = "dataset",
        allow_empty: bool = False,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        total_batches = max(1, (len(secucodes) + batch_size - 1) // batch_size)
        for index, start in enumerate(range(0, len(secucodes), batch_size), start=1):
            chunk = secucodes[start:start + batch_size]
            filter_str = _in_filter("SECUCODE", chunk) + extra_filter
            params: dict[str, Any] = {
                "reportName": report_name,
                "columns": columns,
                "filter": filter_str,
                "pageSize": 500,
                "source": "F10",
                "client": "PC",
            }
            if sort_columns:
                params["sortColumns"] = sort_columns
            if sort_types:
                params["sortTypes"] = sort_types
            rows.extend(
                self.fetch_pages(
                    self.SECURITIES_URL,
                    params,
                    f"{label} [{index}/{total_batches}]",
                    allow_empty=allow_empty,
                )
            )
        return rows

    def fetch_live_quotes(self, codes: Sequence[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        secids = [f"116.{code}" for code in sorted(set(codes))]
        for batch_index, start in enumerate(range(0, len(secids), 100)):
            chunk = secids[start:start + 100]
            params = {
                "secids": ",".join(chunk),
                "fields": "f2,f3,f9,f12,f13,f14,f20,f21,f23,f38,f39,f100,f114,f115",
                "fltt": 2,
                "invt": 2,
            }
            payload = self._request_quote_batch(params, batch_index)
            rows.extend(_quote_rows(payload, "港股行情"))
        return rows

    def _request_quote_batch(self, params: dict[str, Any], batch_index: int) -> dict[str, Any]:
        last_error: Exception | None = None
        for offset in range(len(self.SELECTED_STOCK_URLS)):
            url = self.SELECTED_STOCK_URLS[(batch_index + offset) % len(self.SELECTED_STOCK_URLS)]
            try:
                return self._request(url, params)
            except Exception as error:
                last_error = error
        raise last_error or RuntimeError("港股实时行情读取失败")
