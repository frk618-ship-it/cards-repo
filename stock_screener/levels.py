"""建議進出場點位(依技術面規則計算,僅供參考)。

- 進場區間:月線 MA20 ± 0.5 × ATR(14)(拉回月線附近分批布局,不追高)
- 停損價:進場參考價(MA20)− 2 × ATR
- 目標價:進場參考價 + 2 × 風險(停損距離),即風險報酬比 1 : 2;52 週高點若在中間,列為壓力
- 狀態:
  - 趨勢偏弱(股價或月線在季線 MA60 之下):暫不建議進場
  - 現價高於進場區間:等待拉回
  - 現價在進場區間內:可分批進場
  - 現價低於進場區間(跌破月線、仍在季線之上):等站回月線
- 出場:收盤跌破停損價、或跌破季線;達目標價可分批獲利,並把停損上移到成本。

台股價格依證交所升降單位取整;美股取到 0.01。網頁的 live.js 有相同的計算(tests/test_live_js.py 比對)。
"""

from __future__ import annotations

import math

ATR_BAND = 0.5
STOP_ATR = 2.0
REWARD_RISK = 2.0


def tick(price: float, market: str) -> float:
    """台股升降單位。"""
    if market != "tw":
        return 0.01
    for limit, t in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
        if price < limit:
            return t
    return 5.0


def round_price(v: float, market: str, mode: str = "near") -> float:
    t, x = tick(v, market), v / tick(v, market)
    n = math.floor(x + 1e-9) if mode == "down" else math.ceil(x - 1e-9) if mode == "up" else math.floor(x + 0.5)
    return math.floor(n * t * 100 + 0.5) / 100            # 與 live.js 相同的取整(四捨五入,不用銀行家捨入)


def show(v: float) -> str:
    """與 JavaScript 的 String(number) 相同:90.0 → "90"、87.7 → "87.7"。"""
    return ("%.2f" % v).rstrip("0").rstrip(".")


def levels(m: dict, market: str) -> dict | None:
    """``m``: technical() 的 metrics(需要 price、ma20、ma60、atr、high_52w)。"""
    p, ma20, ma60, atr = (m.get(k) for k in ("price", "ma20", "ma60", "atr"))
    if None in (p, ma20, ma60, atr) or atr <= 0:
        return None
    entry = round_price(ma20, market)
    lo = round_price(ma20 - ATR_BAND * atr, market, "down")
    hi = round_price(ma20 + ATR_BAND * atr, market, "up")
    stop = round_price(ma20 - STOP_ATR * atr, market, "down")
    target = round_price(ma20 + REWARD_RISK * STOP_ATR * atr, market, "up")
    hi52 = m.get("high_52w")
    if p < ma60 or ma20 < ma60:
        status, note = "weak", f"趨勢偏弱(股價或月線在季線 {show(round_price(ma60, market))} 之下),暫不建議進場"
    elif p > hi:
        status, note = "wait", f"現價高於進場區間 {(p / hi - 1) * 100:.1f}%,等待拉回"
    elif p >= lo:
        status, note = "buy", "現價位於進場區間,可分批進場"
    else:
        status, note = "below", "跌破月線但仍在季線之上,等站回月線再考慮"
    return {
        "entry": entry, "entry_low": lo, "entry_high": hi, "stop": stop, "target": target,
        "resistance": round_price(hi52, market) if hi52 and entry < hi52 < target else None,
        "status": status, "note": note,
        "risk_now": (p - stop) / p if p > stop else None,          # 以現價買進到停損的跌幅
    }
