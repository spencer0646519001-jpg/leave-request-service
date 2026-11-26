"""下載政府行政機關辦公日曆表（政府資料開放平臺 dataset 14718）到 data/holidays/。

只在更新資料時手動執行；服務執行時只讀本地檔，不連網。

    python scripts/fetch_holidays.py 2026 2027
"""

import json
import sys
import urllib.request
from pathlib import Path

DATASET_URL = "https://data.gov.tw/api/v2/rest/dataset/14718"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "holidays"
ROC_OFFSET = 1911


def _get(url: str) -> bytes:
    # 平臺會擋 Python 預設的 User-Agent（403）
    req = urllib.request.Request(url, headers={"User-Agent": "leave-request-service/0.1"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _resource_url(distribution: list[dict], year: int) -> str:
    title = f"{year - ROC_OFFSET}年中華民國政府行政機關辦公日曆表"
    matches = [r for r in distribution if r["resourceDescription"] == title]
    if len(matches) != 1:
        raise SystemExit(f"找不到 {year} 年（{title}）的 CSV，資料可能尚未公布")
    return matches[0]["resourceDownloadUrl"]


def main(years: list[int]) -> None:
    distribution = json.loads(_get(DATASET_URL))["result"]["distribution"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for year in years:
        data = _get(_resource_url(distribution, year))
        out = OUT_DIR / f"{year}.csv"
        out.write_bytes(data)
        print(f"{year}: {len(data)} bytes → {out}")


if __name__ == "__main__":
    main([int(y) for y in sys.argv[1:]] or [2026, 2027])
