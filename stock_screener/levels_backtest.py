"""建議進出場點位回測(台股):同一份每月選股名單,比較「照點位進出」和「月底直接買進持有」。

選股名單與權重回測(backtest.py)相同:每月底用當時已公開的資料評分,取前 top_n 檔。差別只在買賣時機:

- 進場規則(levels.py):
  - 可分批進場(現價在進場區間內):月底收盤買進
  - 等待拉回(現價高於區間):掛進場區間上緣的限價單,當月盤中最低價碰到就成交(開盤更低則以開盤價成交)
  - 等站回月線(現價低於區間):收盤回到進場區間下緣以上時買進
  - 趨勢偏弱:當月不買
  - 當月沒成交的單在月底取消,改用新的名單與點位重新判斷
- 出場規則:
  - 收盤跌破停損價,或收盤跌破季線(MA60):以收盤價賣出
  - 盤中碰到目標價:賣出一半(開盤跳空高於目標則以開盤價),剩下一半的停損上移到成本
  - 月底跌出名單:以收盤價賣出(與月底換股相同)
- 已持有、下個月仍在名單內的股票續抱,不重新套用進場規則;沒用到的資金放現金(不計利息)。
- 每檔的資金上限 = 月底淨值 / 名單檔數;交易成本:買 0.1425%,賣 0.1425% + 證交稅 0.3%。

比較五種做法:月底直接買進(基準)、只排除趨勢偏弱、只用進場規則、只用出場規則、進出場都用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .backtest import FEE, TAX, Snapshot, month_ends, score_universe, stats
from .levels import levels
from .scoring import composite

log = logging.getLogger(__name__)

BUY_COST, SELL_COST = FEE, FEE + TAX

MODES = {
    "月底直接買進(基準)": {"entry": "none", "exit": False},
    "只排除趨勢偏弱": {"entry": "skip_weak", "exit": False},
    "只用進場規則": {"entry": "levels", "exit": False},
    "只用出場規則": {"entry": "none", "exit": True},
    "進出場都用(完整規則)": {"entry": "levels", "exit": True},
    "只用停損(不看季線、不賣目標)": {"entry": "none", "exit": True, "ma60": False, "target": False},
    "排除偏弱 + 只用停損": {"entry": "skip_weak", "exit": True, "ma60": False, "target": False},
}


@dataclass
class Pos:
    shares: float
    cost: float                 # 成交價(未含手續費)
    stop: float
    target: float
    half: bool = False          # 已在目標價賣出一半


@dataclass
class Trade:
    sym: str
    buy_date: str
    buy: float
    sell_date: str = ""
    sell: float = 0.0
    reason: str = ""
    parts: list = field(default_factory=list)   # (股數比例, 賣價)


def picks_for(snap: Snapshot, weights: dict, min_score: float, top_n: int) -> list[str]:
    ok = []
    for r in snap.rows:
        s = composite({k: r.get(k) for k in ("technical", "fundamental", "chip")}, weights)
        if s is not None and not r["excluded"] and s >= min_score:
            ok.append((s, r["symbol"]))
    ok.sort(key=lambda x: -x[0])
    return [s for _, s in ok[:top_n]]


def simulate_levels(snaps: list[Snapshot], prices: dict[str, pd.DataFrame], dates: list[pd.Timestamp],
                    weights: dict, min_score: float, top_n: int, entry: str = "levels", exit_rules: bool = True,
                    use_ma60: bool = True, use_target: bool = True) -> dict:
    """逐日模擬。snaps[i] 在 dates[i] 收盤評分(row 需含 levels),期間到 dates[-1]。"""
    syms = sorted({r["symbol"] for s in snaps for r in s.rows})
    idx = pd.DatetimeIndex(sorted(set().union(*(prices[s].index for s in syms if s in prices))))
    idx = idx[(idx >= dates[0]) & (idx <= dates[-1])]
    px = {k: pd.DataFrame({s: prices[s][k] for s in syms if s in prices}).reindex(idx) for k in ("Open", "High", "Low", "Close")}
    full_close = pd.DataFrame({s: prices[s]["Close"] for s in syms if s in prices})
    ma60 = full_close.rolling(60, min_periods=60).mean().reindex(idx)
    close_ff = px["Close"].ffill()

    cash, pos, orders = 1.0, {}, {}
    trades: list[Trade] = []
    open_tr: dict[str, Trade] = {}
    nav_at, rets, exposure, filled, placed = {}, [], [], 0, 0

    def nav(d):
        return cash + sum(p.shares * close_ff.at[d, s] for s, p in pos.items())

    def sell(s, frac, price, d, reason):
        nonlocal cash
        p = pos[s]
        sh = p.shares * frac
        cash += sh * price * (1 - SELL_COST)
        t = open_tr[s]
        t.parts.append((frac if not t.parts else frac * (1 - sum(x[0] for x in t.parts)), price))
        p.shares -= sh
        if frac >= 1 or p.shares <= 1e-12:
            t.sell_date, t.reason = d.date().isoformat(), reason
            t.sell = sum(w * pr for w, pr in t.parts) / sum(w for w, _ in t.parts)
            trades.append(t)
            del pos[s], open_tr[s]

    def buy(s, price, budget, d, L):
        nonlocal cash
        amt = min(budget, cash)
        if amt <= 1e-9 or not price or np.isnan(price):
            return
        cash -= amt
        sh = amt * (1 - BUY_COST) / price
        stop, target = (L["stop"], L["target"]) if L else (-np.inf, np.inf)
        pos[s] = Pos(sh, price, stop, target)
        open_tr[s] = Trade(s, d.date().isoformat(), price)

    for i in range(len(dates) - 1):
        d0, d1 = dates[i], dates[i + 1]
        picks = picks_for(snaps[i], weights, min_score, top_n)
        lv = {r["symbol"]: r.get("levels") for r in snaps[i].rows}
        c0 = close_ff.loc[d0]
        # 月底:跌出名單的賣出,取消未成交的單
        for s in [s for s in pos if s not in picks]:
            sell(s, 1, c0[s], d0, "跌出名單")
        orders = {}
        nav0 = nav(d0)
        nav_at[d0] = nav0
        slot = nav0 / len(picks) if picks else 0
        for s in picks:
            if s in pos or np.isnan(c0.get(s, np.nan)):
                continue
            L = lv.get(s)
            st = L["status"] if L else "na"
            if entry == "none" or (entry == "skip_weak" and st != "weak"):
                buy(s, c0[s], slot, d0, L if exit_rules else None)
            elif entry == "levels" and L:
                placed += 1
                if st == "buy":
                    filled += 1
                    buy(s, c0[s], slot, d0, L if exit_rules else None)
                elif st in ("wait", "below"):
                    orders[s] = (st, L, slot)
        # 逐日
        for d in idx[(idx > d0) & (idx <= d1)]:
            o, h, lo, c = (px[k].loc[d] for k in ("Open", "High", "Low", "Close"))
            for s, (st, L, budget) in list(orders.items()):
                if np.isnan(c.get(s, np.nan)):
                    continue
                if st == "wait" and lo[s] <= L["entry_high"]:
                    buy(s, min(o[s], L["entry_high"]) if not np.isnan(o[s]) else L["entry_high"], budget, d,
                        L if exit_rules else None)
                elif st == "below" and c[s] >= L["entry_low"]:
                    buy(s, c[s], budget, d, L if exit_rules else None)
                else:
                    continue
                filled += 1
                del orders[s]
            if exit_rules:
                for s in list(pos):
                    if np.isnan(c.get(s, np.nan)):
                        continue
                    p = pos[s]
                    if use_target and not p.half and h[s] >= p.target:
                        sell(s, 0.5, max(o[s], p.target) if not np.isnan(o[s]) else p.target, d, "目標價")
                        p.half, p.stop = True, max(p.stop, p.cost)
                    if s in pos and c[s] < p.stop:
                        sell(s, 1, c[s], d, "停損" if not p.half else "回到成本")
                    elif use_ma60 and s in pos and not np.isnan(ma60.at[d, s]) and c[s] < ma60.at[d, s]:
                        sell(s, 1, c[s], d, "跌破季線")
        nav1 = nav(d1)
        rets.append(nav1 / nav0 - 1)
        exposure.append(1 - cash / nav1 if nav1 else 0)
    d_end = dates[-1]
    for s in list(pos):                                    # 期末結算(不扣賣出成本,與基準一致的月報酬已在上面算完)
        t = open_tr[s]
        t.parts.append(((1 - sum(x[0] for x in t.parts)) if t.parts else 1, close_ff.at[d_end, s]))
        t.sell = sum(w * pr for w, pr in t.parts) / sum(w for w, _ in t.parts)
        t.sell_date, t.reason = d_end.date().isoformat(), "期末持有"
        trades.append(t)
    tr = [t.sell / t.buy - 1 for t in trades]
    reasons = pd.Series([t.reason for t in trades]).value_counts().to_dict() if trades else {}
    return {"returns": rets, "exposure": float(np.mean(exposure)) if exposure else None,
            "trades": len(trades), "trade_avg": float(np.mean(tr)) if tr else None,
            "trade_win": float(np.mean([x > 0 for x in tr])) if tr else None,
            "fill_rate": filled / placed if placed else None, "reasons": reasons}


def attach_levels(snaps: list[Snapshot], prices: dict[str, pd.DataFrame], bench: pd.Series, cfg, market_key="tw"):
    """給每個 row 補上當時的建議點位(若 score_universe 沒有算)。"""
    from .scoring import technical

    mk = cfg.markets[market_key]
    for sn in snaps:
        ts = pd.Timestamp(sn.date)
        for r in sn.rows:
            if "levels" in r:
                continue
            df = prices[r["symbol"]]
            tech = technical(df[df.index <= ts], bench[bench.index <= ts], mk.technical)
            r["levels"] = levels(tech["metrics"], market_key)


def run(cfg, raw, prices, industries, start, end, weights=None, market_key="tw", snaps=None) -> dict:
    mk = cfg.markets[market_key]
    weights = weights or mk.weights
    bench = prices[mk.benchmark]["Close"].dropna()
    dates = month_ends(bench.index, start, end)
    if snaps is None:
        snaps = [score_universe(cfg, market_key, prices, bench, raw, industries, d.date().isoformat()) for d in dates]
    attach_levels(snaps, prices, bench, cfg, market_key)
    status = pd.Series([r["levels"]["status"] for sn in snaps[:-1] for r in sn.rows
                        if r["symbol"] in picks_for(sn, weights, cfg.min_score, cfg.top_n) and r.get("levels")])
    labels = [d.date().isoformat() for d in dates[1:]]
    half = len(labels) // 2
    out = {"start": dates[0].date().isoformat(), "end": dates[-1].date().isoformat(), "months": len(labels),
           "weights": weights, "top_n": cfg.top_n, "min_score": cfg.min_score, "dates": labels,
           "pick_status": status.value_counts().to_dict(), "modes": {}}
    for name, m in MODES.items():
        sim = simulate_levels(snaps, prices, dates, weights, cfg.min_score, cfg.top_n, m["entry"], m["exit"],
                              m.get("ma60", True), m.get("target", True))
        r = sim.pop("returns")
        out["modes"][name] = {**m, **sim, "returns": r, "stats": stats(r), "first": stats(r[:half]),
                              "second": stats(r[half:])}
    base = np.array(next(iter(out["modes"].values()))["returns"])
    for m in out["modes"].values():                      # 與基準的每月報酬差:平均與 t 值
        d = np.array(m["returns"]) - base
        m["diff"] = float(d.mean())
        m["t"] = float(d.mean() / (d.std(ddof=1) / np.sqrt(len(d)))) if d.std(ddof=1) > 0 else None
        log.info("%s:年化 %.1f%%", name, (out["modes"][name]["stats"].get("cagr") or 0) * 100)
    return out


def _p(v, d=1, sign=True):
    return "—" if v is None else (f"{v * 100:+.{d}f}%" if sign else f"{v * 100:.{d}f}%")


def render_markdown(res: dict) -> str:
    half = res["months"] // 2
    st = res["pick_status"]
    tot = sum(st.values()) or 1
    name = {"buy": "可分批進場", "wait": "等待拉回", "below": "等站回月線", "weak": "趨勢偏弱"}
    lines = [f"# 進出場點位回測(台股):{res['start']} ~ {res['end']}({res['months']} 個月)", "",
             "每月底的選股名單與權重回測相同(現行權重,前 "
             f"{res['top_n']} 檔、門檻 {res['min_score']:g} 分),只比較買賣時機。規則見 `stock_screener/levels_backtest.py`。", "",
             "入選當下的點位狀態:" + "、".join(f"{name.get(k, k)} {v} 次({v / tot * 100:.0f}%)" for k, v in st.items()), "",
             "| 做法 | 年化報酬 | 年化波動 | 夏普值 | 最大回撤 | 月勝率 | 平均持股比重 | 交易次數 | 每筆平均 | 每筆勝率 | "
             f"前 {half} 個月年化 | 後 {res['months'] - half} 個月年化 | 與基準月均差(t 值) |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for k, m in res["modes"].items():
        s = m["stats"]
        lines.append(f"| {k} | {_p(s.get('cagr'))} | {_p(s.get('vol'), 1, False)} | {s.get('sharpe') or 0:.2f} | "
                     f"{_p(s.get('max_dd'))} | {s.get('win', 0) * 100:.0f}% | {_p(m['exposure'], 0, False)} | {m['trades']} | "
                     f"{_p(m['trade_avg'])} | {_p(m['trade_win'], 0, False)} | {_p(m['first'].get('cagr'))} | {_p(m['second'].get('cagr'))} | "
                     + ("—" if m.get("t") is None else f"{_p(m['diff'], 2)}({m['t']:+.2f})") + " |")
    lines += ["", "出場原因統計:", ""]
    for k, m in res["modes"].items():
        if m["reasons"]:
            lines.append(f"- {k}:" + "、".join(f"{r} {n}" for r, n in m["reasons"].items())
                         + (f";限價單成交率 {_p(m['fill_rate'], 0, False)}" if m.get("fill_rate") is not None else ""))
    lines += ["", "- 平均持股比重:資金平均有多少比例在股票上(其餘為現金,不計利息)。",
              "- 限制:選股範圍是今天的大型股(存活者偏差);只用日線資料,盤中先碰停損還是先碰目標無法分辨(停損以收盤價判斷);"
              "期間約 4 年,不代表未來績效。"]
    return "\n".join(lines) + "\n"
