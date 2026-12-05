"""網頁的即時診斷引擎(stock_screener/live.js)必須與 Python 版評分一致。需要 node,沒有就略過。"""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stock_screener.chips import chip
from stock_screener.config import load_config
from stock_screener.scoring import fundamental, fundamental_metrics, technical

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="需要 node")


def series(seed: int, n: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0008, 0.02, n)))
    high = close * (1 + rng.uniform(0, 0.02, n))
    low = close * (1 - rng.uniform(0, 0.02, n))
    vol = rng.integers(1_000_000, 5_000_000, n).astype(float)
    idx = pd.date_range("2025-01-01", periods=n, freq="B")
    return pd.DataFrame({"Close": close, "High": high, "Low": low, "Volume": vol}, index=idx)


def chips_raw(dates: list[str], seed: int) -> dict:
    rng = np.random.default_rng(seed)
    inst, margin, holding = [], [], []
    for i, d in enumerate(dates):
        for name in ("Foreign_Investor", "Investment_Trust", "Dealer_self"):
            inst.append({"date": d, "name": name, "buy": int(rng.integers(0, 3e6)), "sell": int(rng.integers(0, 3e6))})
        margin.append({"date": d, "MarginPurchaseTodayBalance": 5000 + 40 * i + int(rng.integers(0, 200))})
        holding.append({"date": d, "ForeignInvestmentSharesRatio": 40 + 0.05 * i, "NumberOfSharesIssued": 1e9})
    return {"inst": inst, "margin": margin, "holding": holding}


def run_js(payload: dict) -> dict:
    out = subprocess.run(["node", str(ROOT / "tests" / "live_harness.js")], input=json.dumps(payload),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def close_enough(a, b, tol=1e-6):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_js_matches_python(seed):
    cfg = load_config(ROOT / "config" / "stock_screener.yaml")
    mk = cfg.markets["tw"]
    df, bench = series(seed), series(seed + 100)
    dates = [d.strftime("%Y-%m-%d") for d in df.index]
    raw = chips_raw(dates[-25:], seed)
    info = {"returnOnEquity": 0.18, "operatingMargins": 0.12, "grossMargins": 0.3, "revenueGrowth": 0.08,
            "earningsGrowth": 0.15, "debtToEquity": 60, "currentRatio": 1.6, "freeCashflow": 4e9, "marketCap": 1e11,
            "trailingPE": 18, "trailingEps": 5, "dividendRate": 3, "currentPrice": 90}
    py_t = technical(df, bench["Close"], mk.technical)
    py_c = chip(raw, df["Volume"], mk.chip)
    py_f = fundamental(info, mk.fundamental)
    js = run_js({"bars": [{"date": d, "close": r.Close, "high": r.High, "low": r.Low, "volume": r.Volume}
                          for d, r in zip(dates, df.itertuples())],
                 "bench": bench["Close"].tolist(), "chips": raw, "metrics": fundamental_metrics(info),
                 "spec": {"technical": mk.technical, "chip": mk.chip, "fundamental": mk.fundamental}})

    assert js["tech"]["score"] == py_t["score"] and js["tech"]["signals"] == py_t["signals"]
    assert js["tech"]["parts"] == py_t["parts"]
    for k, v in py_t["metrics"].items():
        assert close_enough(js["tech"]["metrics"].get(k), v), k
    assert js["chip"]["score"] == py_c["score"] and js["chip"]["signals"] == py_c["signals"]
    assert js["chip"]["parts"] == py_c["parts"]
    for k, v in py_c["metrics"].items():
        assert close_enough(js["chip"]["metrics"].get(k), v), k
    assert js["fund"]["score"] == py_f["score"] and js["fund"]["parts"] == py_f["parts"]
    from stock_screener.levels import levels
    for mkt in ("tw", "us"):
        py_l = levels(py_t["metrics"], mkt)
        assert py_l is not None and py_l["stop"] < py_l["entry_low"] <= py_l["entry"] <= py_l["entry_high"] < py_l["target"]
        for k, v in py_l.items():
            assert (close_enough(js["levels"][mkt][k], v) if isinstance(v, float) else js["levels"][mkt][k] == v), (mkt, k)


def test_tw_statements_ttm():
    """季報:損益是單季、現金流量是年初累計;TTM 與年增率要算對。"""
    q = ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]
    inc = []
    for i, d in enumerate(q):
        for t, v in (("Revenue", 100 + 10 * i), ("GrossProfit", 40 + 5 * i), ("OperatingIncome", 20 + 2 * i),
                     ("EquityAttributableToOwnersOfParent", 10 + i), ("EPS", 1 + 0.1 * i)):
            inc.append({"date": d, "type": t, "value": v})
    bal = [{"date": "2026-06-30", "type": t, "value": v} for t, v in (
        ("Equity", 200), ("EquityAttributableToOwnersOfParent", 190), ("Liabilities", 100), ("LongtermBorrowings", 30),
        ("BondsPayable", 20), ("CurrentAssets", 150), ("CurrentLiabilities", 75))]
    cf = [{"date": d, "type": t, "value": v} for d, t, v in (
        ("2025-06-30", "CashFlowsFromOperatingActivities", 20), ("2025-06-30", "PropertyAndPlantAndEquipment", -8),
        ("2025-12-31", "CashFlowsFromOperatingActivities", 50), ("2025-12-31", "PropertyAndPlantAndEquipment", -20),
        ("2026-06-30", "CashFlowsFromOperatingActivities", 30), ("2026-06-30", "PropertyAndPlantAndEquipment", -10))]
    js = run_js({"bars": [], "bench": [], "chips": None, "metrics": None,
                 "spec": {"technical": {}, "chip": {}, "fundamental": {}},
                 "statements": {"income": inc, "balance": bal, "cashflow": cf,
                                "per": [{"date": "2026-07-01", "dividend_yield": 3.0, "PBR": 2}],
                                "holding": [{"date": "2026-07-01", "NumberOfSharesIssued": 10}], "price": 50}})["tw"]
    from stock_screener.backtest import tw_metrics                       # 回測用的 Python 版必須一致
    py = tw_metrics({"income": inc, "balance": bal, "cashflow": cf,
                     "per": [{"date": "2026-07-01", "dividend_yield": 3.0}],
                     "holding": [{"date": "2026-07-01", "NumberOfSharesIssued": 10}]}, "2026-12-31", 50)
    for k, v in py.items():
        assert close_enough(js.get(k), v), k
    early = tw_metrics({"income": inc, "balance": bal, "cashflow": cf}, "2026-08-01", 50)   # Q2 季報 8/14 才公告
    assert close_enough(early["eps"], 1.0 + 1.1 + 1.2 + 1.3) and early["revenue_growth"] is None   # 只到 2026Q1
    assert early["debt_to_equity"] is None                               # 6/30 的資產負債表也還沒公告

    ttm_rev, ttm_ni = 110 + 120 + 130 + 140, 11 + 12 + 13 + 14
    assert close_enough(js["roe"], ttm_ni / 190)
    assert close_enough(js["gross_margin"], (45 + 50 + 55 + 60) / ttm_rev)
    assert close_enough(js["revenue_growth"], 140 / 100 - 1) and close_enough(js["earnings_growth"], 14 / 10 - 1)
    assert close_enough(js["eps"], 1.1 + 1.2 + 1.3 + 1.4) and close_enough(js["pe"], 50 / 5.0)
    assert close_enough(js["debt_to_equity"], 50 / 200 * 100) and close_enough(js["current_ratio"], 2)
    assert close_enough(js["fcf_yield"], ((30 + 50 - 20) + (-10 - 20 + 8)) / 500)   # TTM CFO 60、資本支出 −22
    assert close_enough(js["dividend_yield"], 0.03)
