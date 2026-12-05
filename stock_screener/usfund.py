"""美股財務指標(給網頁的即時診斷用)。

瀏覽器無法直接向 Yahoo 取資料(不允許跨網域),所以由 GitHub Actions 每天更新
``data/stock_screener/us_fundamentals.json``:範圍是 FinMind 美股清單中市值 ≥ ``min_cap`` 的股票
加上設定檔的美股,每次只更新最舊的一批(``max_fetch``),約一週輪完一遍。網頁抓美股的即時股價後,
用這裡的指標評分(本益比、PEG、殖利率會用即時股價重算)。

檔案格式:``{"updated": "YYYY-MM-DD", "stocks": {symbol: entry}}``,entry:
``n`` 名稱、``ln`` 英文全名、``s`` 產業大類、``i`` 產業、``f`` 是否金融業、``m`` 指標、``dr`` 每股股利、
``p`` 抓取時的股價、``d`` 抓取日期。
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path

from .data import is_complete
from .scoring import FINANCIAL_SECTORS, fundamental_metrics

log = logging.getLogger(__name__)

KEEP = ("roe", "operating_margin", "gross_margin", "revenue_growth", "earnings_growth", "debt_to_equity",
        "current_ratio", "fcf_yield", "pe", "peg", "dividend_yield", "eps", "pb", "market_cap")
SUFFIX = re.compile(r"\s+(Common Stock|Ordinary Shares|American Depositary Shares|Class [A-C].*|"
                    r"New York Registry Shares|Depositary Shares).*$", re.I)


def load(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("%s 無法讀取,重新建立", path)
    return {"updated": "", "stocks": {}}


def save(path: Path, store: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store["stocks"] = dict(sorted(store["stocks"].items()))
    path.write_text(json.dumps(store, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def universe(rows: list[dict], min_cap: float) -> dict[str, str]:
    """FinMind ``USStockInfo`` -> {Yahoo 代號: 名稱},市值 ≥ min_cap、仍在交易的股票(ETF 市值為 0,不含),市值大的在前。"""
    latest: dict[str, dict] = {}
    for r in rows:
        sid = str(r.get("stock_id", ""))
        if sid not in latest or str(r.get("date", "")) >= str(latest[sid].get("date", "")):
            latest[sid] = r
    newest = max((str(r.get("date", "")) for r in latest.values()), default="")
    cutoff = (date.fromisoformat(newest) - timedelta(days=45)).isoformat() if newest else ""
    picked = []
    for sid, r in latest.items():
        try:
            cap = float(r.get("MarketCap") or 0)
        except (TypeError, ValueError):
            cap = 0
        if cap >= min_cap and sid and not sid.startswith("^") and str(r.get("date", "")) >= cutoff:   # 已下市的資料日期很舊
            picked.append((cap, re.sub(r"[./]", "-", sid).upper(), SUFFIX.sub("", str(r.get("stock_name") or sid)).strip()))
    return {sym: name for _, sym, name in sorted(picked, reverse=True)}          # 市值大的先更新


def entry(info: dict, name: str, today: date, keep_name: bool = False) -> dict:
    m = fundamental_metrics(info)
    price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")
    sector = str(info.get("sector") or "")
    e = {"n": name if keep_name else info.get("shortName") or name, "ln": info.get("longName") or "", "s": sector,
         "i": str(info.get("industry") or ""), "f": sector in FINANCIAL_SECTORS,
         "m": {k: (round(m[k], 6) if isinstance(m.get(k), float) else m.get(k)) for k in KEEP},
         "dr": info.get("dividendRate") or info.get("trailingAnnualDividendRate"), "p": price, "d": today.isoformat()}
    return {k: v for k, v in e.items() if v not in (None, "")}


def refresh(path: Path, names: dict[str, str], info_fn, today: date, max_fetch: int = 300,
            max_age_days: int = 7, deadline: float | None = None, keep_name: bool = False,
            label: str = "美股") -> dict:
    """更新最舊(或還沒有)的 ``max_fetch`` 檔;``names``: {代號: 名稱}。不在範圍內的舊資料會移除。
    ``keep_name``: 用 ``names`` 的名稱(台股中文名稱),不用 Yahoo 的英文簡稱。台股也用同一個函式(tw_fundamentals.json)。"""
    store = load(path)
    stocks = {s: e for s, e in store["stocks"].items() if s in names}
    age = lambda s: (today - date.fromisoformat(stocks[s]["d"])).days if s in stocks else 10 ** 6  # noqa: E731
    todo = sorted((s for s in names if age(s) >= max_age_days), key=lambda s: -age(s))[:max_fetch]
    log.info("%s財務資料:範圍 %d 檔,已有 %d 檔,本次更新 %d 檔", label, len(names), len(stocks), len(todo))
    done = 0
    for s in todo:
        if deadline and time.time() > deadline:
            log.info("時間到,先更新到這裡(%d 檔)", done)
            break
        try:
            info = info_fn(s)
        except Exception as exc:  # noqa: BLE001
            log.warning("%s 失敗:%s", s, exc)
            info = {}
        if is_complete(info) or (info and s not in stocks):
            stocks[s] = entry(info, names[s], today, keep_name)
        elif s in stocks:
            stocks[s]["d"] = today.isoformat()       # 這次沒拿到完整資料:保留舊的,下一輪再試
        else:
            stocks[s] = {"n": names[s], "d": today.isoformat()}
        done += 1
    store = {"updated": today.isoformat(), "stocks": stocks}
    save(path, store)
    return store


def page_list(store: dict) -> list[list[str]]:
    """網頁用的美股清單 [[代號, 名稱], ...](英文名稱搜尋)。"""
    return [[s, e.get("n", s)] for s, e in store.get("stocks", {}).items()]
