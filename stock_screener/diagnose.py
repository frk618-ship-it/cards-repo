"""個股診斷:判斷一檔股票是否為績優股,並說明優勢、弱點與未通過的條件。

判定(與每日選股同一套規則與門檻):
- 績優股:通過所有必要條件,且綜合分數 ≥ min_score(精選股 = 績優股中分數最高的 top_n 檔)
- 觀察:綜合分數 ≥ min_score − 10,或分數達標但有未通過的必要條件
- 不符合:其餘
- 資料不足:沒有足夠的價格或財務資料可以評分
"""

from __future__ import annotations

import json
from pathlib import Path

WATCH_MARGIN = 10
MAX_STORED = 200

# 指標 -> (中文名稱, 區段, 原始數值欄位, 格式)
LABELS: dict[str, tuple[str, str, str, str]] = {
    "trend": ("均線排列", "technical", "", "trend"),
    "momentum": ("6 個月漲幅", "technical", "ret_6m", "pct"),
    "rel_strength": ("3 個月相對大盤", "technical", "rel_3m", "pct"),
    "rsi": ("RSI(14)", "technical", "rsi", "int"),
    "macd": ("MACD 柱狀體", "technical", "macd_hist", "sign"),
    "kd": ("KD 指標", "technical", "k", "kd"),
    "high_52w": ("距 52 週高點", "technical", "off_52w_high", "neg_pct"),
    "volume": ("量能(5 日 / 60 日均量)", "technical", "vol_ratio", "x"),
    "roe": ("ROE", "fundamental", "roe", "pct0"),
    "operating_margin": ("營業利益率", "fundamental", "operating_margin", "pct0"),
    "gross_margin": ("毛利率", "fundamental", "gross_margin", "pct0"),
    "revenue_growth": ("營收年增率", "fundamental", "revenue_growth", "pct"),
    "earnings_growth": ("盈餘年增率", "fundamental", "earnings_growth", "pct"),
    "debt_to_equity": ("負債 / 股東權益", "fundamental", "debt_to_equity", "pp"),
    "current_ratio": ("流動比率", "fundamental", "current_ratio", "x"),
    "fcf_yield": ("自由現金流殖利率", "fundamental", "fcf_yield", "pct0"),
    "pe": ("本益比", "fundamental", "pe", "num"),
    "peg": ("PEG", "fundamental", "peg", "num"),
    "dividend_yield": ("現金殖利率", "fundamental", "dividend_yield", "pct0"),
    "foreign_net": ("外資 20 日買賣超", "chip", "foreign_net_lots", "lots"),
    "trust_net": ("投信 20 日買賣超", "chip", "trust_net_lots", "lots"),
    "inst_buy_days": ("近 10 日法人買超天數", "chip", "inst_buy_days", "days"),
    "foreign_holding": ("外資持股比例變化", "chip", "foreign_holding", "ppt"),
    "margin_change": ("融資餘額 20 日變化", "chip", "margin_change", "pct"),
}
SECTION_NAMES = {"technical": "技術", "fundamental": "財務", "chip": "籌碼"}


def fmt(kind: str, v, sec: dict | None = None) -> str:
    if kind == "trend":
        p = (sec or {}).get("parts", {}).get("trend")
        return "—" if p is None else f"{round(p * 4)}/4 項多頭條件"
    if kind == "kd":
        m = (sec or {}).get("metrics", {})
        return "—" if m.get("k") is None else f"K {m['k']:.0f} / D {m['d']:.0f}"
    if v is None:
        return "—"
    return {
        "pct": lambda: f"{v * 100:+.1f}%",
        "pct0": lambda: f"{v * 100:.1f}%",
        "neg_pct": lambda: f"-{v * 100:.1f}%",
        "int": lambda: f"{v:.0f}",
        "num": lambda: f"{v:,.2f}",
        "sign": lambda: "翻正" if v > 0 else "為負",
        "x": lambda: f"{v:.2f} 倍",
        "pp": lambda: f"{v:.0f}%",
        "ppt": lambda: f"{v:+.2f} 個百分點",
        "lots": lambda: f"{v:+,.0f} 張",
        "days": lambda: f"{v} / 10 日",
    }[kind]()


def _items(row: dict, specs: dict[str, dict], cond) -> list[dict]:
    out = []
    for sec_key in ("technical", "fundamental", "chip"):
        sec = row.get(sec_key) or {}
        spec = specs.get(sec_key) or {}
        for k, v in (sec.get("parts") or {}).items():
            if v is None or not cond(v) or k not in LABELS:
                continue
            label, _, field, kind = LABELS[k]
            out.append({"key": k, "section": SECTION_NAMES[sec_key], "label": label,
                        "value": fmt(kind, (sec.get("metrics") or {}).get(field), sec),
                        "score": round(v * 100), "weight": float((spec.get(k) or {}).get("weight", 1))})
    return out


def diagnose_row(row: dict, market: dict, cfg, specs: dict[str, dict]) -> dict:
    """``market``: the screened market (for the percentile); ``specs``: section -> metric spec."""
    s = row.get("score")
    failed = row.get("excluded") or []
    if s is None:
        level = "資料不足"
    elif not failed and s >= cfg.min_score:
        level = "績優股"
    elif s >= cfg.min_score - WATCH_MARGIN:
        level = "觀察"
    else:
        level = "不符合"
    universe = [r["score"] for r in market["rows"] if r["score"] is not None and r["symbol"] != row["symbol"]]
    pct = round(100 * sum(x < s for x in universe) / len(universe)) if s is not None and universe else None
    strengths = sorted(_items(row, specs, lambda v: v >= 0.75), key=lambda x: (-x["weight"], -x["score"]))[:5]
    weaknesses = sorted(_items(row, specs, lambda v: v <= 0.3), key=lambda x: (-x["weight"], x["score"]))[:5]

    secs = [f"{SECTION_NAMES[k]} {row[k]['score']:.0f}" for k in ("technical", "fundamental", "chip")
            if (row.get(k) or {}).get("score") is not None]
    if level == "資料不足":
        summary = "價格或財務資料不足,無法評分。"
    else:
        summary = f"綜合 {s:.1f} 分(門檻 {cfg.min_score:g});" + "、".join(secs) + "。"
        if pct is not None:
            summary += f"勝過{market['name']}選股範圍內 {pct}% 的股票。"
        if failed:
            summary += "未通過:" + "、".join(failed) + "。"
        elif level == "觀察":
            summary += f"距門檻差 {cfg.min_score - s:.1f} 分。"
    return {"level": level, "summary": summary, "percentile": pct, "strengths": strengths,
            "weaknesses": weaknesses, "failed": failed}


def specs_of(market_cfg) -> dict[str, dict]:
    return {"technical": market_cfg.technical, "fundamental": market_cfg.fundamental, "chip": market_cfg.chip}


# ---------------------------------------------------------------- stored diagnoses

def load_store(path: Path) -> dict[str, dict]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {}


def save_store(path: Path, store: dict[str, dict]) -> None:
    keep = sorted(store.items(), key=lambda kv: kv[1].get("requested", kv[1]["date"]), reverse=True)[:MAX_STORED]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(keep)), ensure_ascii=False, indent=1), encoding="utf-8")
