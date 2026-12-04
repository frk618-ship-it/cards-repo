"""台股籌碼面:三大法人買賣超、融資餘額、外資持股比例(FinMind,免費等級即可)。

FinMind 免金鑰每小時約 300 次請求;設定環境變數 ``FINMIND_TOKEN``(免費註冊)可提高上限。
每檔股票每次執行約 3 次請求(法人、融資融券、外資持股)。
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Callable

import pandas as pd

from .scoring import ramp, weighted

log = logging.getLogger(__name__)

API = "https://api.finmindtrade.com/api/v4/data"
WINDOW = 20          # 買賣超、持股與融資變化的觀察天數(交易日)
STREAK_WINDOW = 10   # 法人買超天數的觀察天數

FOREIGN = ("Foreign_Investor", "Foreign_Dealer_Self")
TRUST = ("Investment_Trust",)
DEALER = ("Dealer_self", "Dealer_Hedging")


class RateLimited(RuntimeError):
    pass


def http_get_json(url: str, token: str | None = None, timeout: float = 30) -> dict:
    headers = {"User-Agent": "Mozilla/5.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:   # FinMind answers 402 with a JSON body when over quota
        body = exc.read()
        try:
            return json.loads(body)
        except ValueError:
            raise exc from None


class FinMindSource:
    def __init__(self, token: str | None = None, fetch: Callable[..., dict] = http_get_json, pause: float = 0.2):
        self.token = token if token is not None else os.environ.get("FINMIND_TOKEN") or None
        self.fetch = fetch
        self.pause = pause
        self.limited = False

    def dataset(self, name: str, stock_id: str | None = None, start: str | None = None) -> list[dict]:
        if self.limited:
            raise RateLimited("FinMind 請求次數已達上限")
        params = {"dataset": name}
        if stock_id:
            params["data_id"] = stock_id
        if start:
            params["start_date"] = start
        url = API + "?" + urllib.parse.urlencode(params)
        last: Exception | None = None
        for attempt in range(3):
            try:
                j = self.fetch(url, self.token)
                status = j.get("status")
                if status == 200:
                    time.sleep(self.pause)
                    return j.get("data") or []
                if status == 402 or "upper limit" in str(j.get("msg", "")):
                    self.limited = True
                    raise RateLimited(f"FinMind: {j.get('msg')}")
                last = RuntimeError(f"FinMind {name} {stock_id}: {status} {j.get('msg')}")
            except RateLimited:
                raise
            except Exception as exc:  # network: retry
                last = exc
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(str(last))

    def chips(self, stock_id: str, start: str) -> dict:
        return {
            "inst": self.dataset("TaiwanStockInstitutionalInvestorsBuySell", stock_id, start),
            "margin": self.dataset("TaiwanStockMarginPurchaseShortSale", stock_id, start),
            "holding": self.dataset("TaiwanStockShareholding", stock_id, start),
        }

    def stock_list(self) -> list[dict]:
        return self.dataset("TaiwanStockInfo")


def stock_id(symbol: str) -> str:
    return symbol.split(".")[0]


def load_chips(symbols: list[str], source: FinMindSource, today: date | None = None,
               workers: int = 3) -> dict[str, dict]:
    """Raw chip data per Taiwan symbol; symbols that fail (or hit the rate limit) are left out."""
    start = ((today or date.today()) - timedelta(days=50)).isoformat()

    def one(sym: str):
        try:
            return sym, source.chips(stock_id(sym), start)
        except RateLimited as exc:
            return sym, exc
        except Exception as exc:
            log.warning("籌碼資料 %s 失敗:%s", sym, exc)
            return sym, None

    out: dict[str, dict] = {}
    limited = False
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for sym, data in ex.map(one, symbols):
            if isinstance(data, RateLimited):
                limited = True
            elif data:
                out[sym] = data
    if limited:
        log.warning("FinMind 請求次數已達上限,%d / %d 檔沒有籌碼資料(可設定 FINMIND_TOKEN 提高上限)",
                    len(symbols) - len(out), len(symbols))
    return out


# ---------------------------------------------------------------- scoring

def daily_flows(inst: list[dict]) -> pd.DataFrame:
    """Per-date net buy (shares): foreign / trust / dealer / total, oldest first."""
    if not inst:
        return pd.DataFrame(columns=["foreign", "trust", "dealer", "total"])
    df = pd.DataFrame(inst)
    df["net"] = df["buy"].astype(float) - df["sell"].astype(float)
    group = df["name"].map(lambda n: "foreign" if n in FOREIGN else "trust" if n in TRUST
                           else "dealer" if n in DEALER else "other")
    piv = df.assign(group=group).pivot_table(index="date", columns="group", values="net", aggfunc="sum").fillna(0.0)
    for c in ("foreign", "trust", "dealer"):
        if c not in piv:
            piv[c] = 0.0
    piv["total"] = piv["foreign"] + piv["trust"] + piv["dealer"]
    return piv.sort_index()[["foreign", "trust", "dealer", "total"]]


def _streak(s: pd.Series) -> int:
    n = 0
    for v in reversed(s.tolist()):
        if v > 0:
            n += 1
        else:
            break
    return n


def chip(raw: dict | None, volume: pd.Series | None, spec: dict[str, dict]) -> dict:
    out: dict = {"metrics": {}, "parts": {}, "signals": [], "score": None, "coverage": 0.0}
    if not raw or not spec:
        return out
    flows = daily_flows(raw.get("inst") or []).iloc[-WINDOW:]
    vol = None
    if volume is not None:
        v = volume.dropna()
        vol = float(v.iloc[-len(flows):].sum()) if len(flows) and len(v) else None
    m: dict = {}
    if len(flows) >= 5:
        m["foreign_net_lots"] = round(float(flows["foreign"].sum()) / 1000)
        m["trust_net_lots"] = round(float(flows["trust"].sum()) / 1000)
        m["dealer_net_lots"] = round(float(flows["dealer"].sum()) / 1000)
        if vol:
            m["foreign_net"] = float(flows["foreign"].sum()) / vol
            m["trust_net"] = float(flows["trust"].sum()) / vol
        last = flows["total"].iloc[-STREAK_WINDOW:]
        m["inst_buy_days"] = int((last > 0).sum())
        m["foreign_streak"] = _streak(flows["foreign"])
        m["trust_streak"] = _streak(flows["trust"])
        m["days"] = len(flows)

    hold = sorted(raw.get("holding") or [], key=lambda r: r["date"])
    ratios = [float(r["ForeignInvestmentSharesRatio"]) for r in hold if r.get("ForeignInvestmentSharesRatio") is not None]
    if len(ratios) >= 5:
        base = ratios[-(WINDOW + 1)] if len(ratios) > WINDOW else ratios[0]
        m["foreign_holding"] = ratios[-1] - base            # 百分點
        m["foreign_holding_pct"] = ratios[-1]

    mar = sorted(raw.get("margin") or [], key=lambda r: r["date"])
    bal = [float(r["MarginPurchaseTodayBalance"]) for r in mar if r.get("MarginPurchaseTodayBalance") is not None]
    if len(bal) >= 5:
        base = bal[-(WINDOW + 1)] if len(bal) > WINDOW else bal[0]
        m["margin_balance_lots"] = int(bal[-1])
        if base >= 100:                                       # 融資餘額太小時變化率沒有意義
            m["margin_change"] = bal[-1] / base - 1

    parts = {}
    for key, c in spec.items():
        s = ramp(m.get(key), float(c.get("bad", 0)), float(c.get("good", 1)))
        parts[key] = round(s, 3) if s is not None else None
    out["score"], out["coverage"] = weighted(parts, spec)
    out["parts"], out["metrics"] = parts, m

    sig = out["signals"]
    if m.get("foreign_streak", 0) >= 3:
        sig.append(f"外資連買 {m['foreign_streak']} 日")
    if m.get("trust_streak", 0) >= 3:
        sig.append(f"投信連買 {m['trust_streak']} 日")
    if len(flows) >= 5 and (flows["foreign"].iloc[-5:].sum() > 0) and (flows["trust"].iloc[-5:].sum() > 0):
        sig.append("土洋同買")
    if m.get("margin_change") is not None and m["margin_change"] >= 0.15:
        sig.append("融資大增")
    if (m.get("foreign_net") or 0) <= -0.05:
        sig.append("外資大賣")
    return out
