"""個股即時診斷(Streamlit):輸入台股 / 美股代號或公司名稱,立即判斷是否為績優股。

部署:Streamlit Community Cloud → Create app → 這個 repo、main 分支、Main file path `app.py`。
選填 secret:FINMIND_TOKEN(提高台股籌碼資料的請求上限)。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import streamlit as st

from stock_screener.cli import TZ, Sources, diagnose_symbols
from stock_screener.config import load_config
from stock_screener.diagnose import SECTION_NAMES
from stock_screener.report import _clean, load_latest
from stock_screener.resolve import Resolver, load_tw_list, parse_queries

ROOT = Path(__file__).resolve().parent
WORK = Path(tempfile.gettempdir()) / "stock-screener"        # 雲端主機上可寫入的快取位置
LEVEL_STYLE = {"績優股": ("✅", "#1a7f37"), "觀察": ("⚠️", "#9a5b00"), "不符合": ("❌", "#c0362c"), "資料不足": ("❔", "#6b6d70")}
EXAMPLES = ["台積電", "2454", "長榮", "AAPL", "輝達", "0056"]

st.set_page_config(page_title="個股診斷|台股 / 美股績優股", page_icon="📈", layout="centered")

for key in ("FINMIND_TOKEN",):
    try:
        if key in st.secrets and not os.environ.get(key):
            os.environ[key] = str(st.secrets[key])
    except Exception:  # 沒有 secrets.toml
        pass


@st.cache_resource
def setup():
    WORK.mkdir(parents=True, exist_ok=True)
    for name in ("fundamentals.json", "tw_stocks.json"):
        src, dst = ROOT / "data" / "stock_screener" / name, WORK / name
        if src.exists() and not dst.exists():
            shutil.copy(src, dst)
    return load_config(ROOT / "config" / "stock_screener.yaml")


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def tw_list(day: str) -> list:
    from stock_screener.chips import FinMindSource

    return load_tw_list(WORK / "tw_stocks.json", FinMindSource().stock_list)


@st.cache_data(ttl=3600, show_spinner=False)
def latest(day: str):
    return load_latest(ROOT / "reports" / "stocks")


@st.cache_data(ttl=3600, show_spinner=False, max_entries=500)
def diagnose(market: str, symbol: str, name: str, day: str) -> dict | None:
    """One stock, cached for an hour so repeated lookups are instant."""
    from stock_screener.chips import FinMindSource
    from stock_screener.data import YahooSource

    cfg = setup()
    src = Sources(YahooSource(), FinMindSource(), tw_list(day))
    rows = diagnose_symbols(cfg, src, {market: {symbol: name}}, WORK / "fundamentals.json",
                            datetime.fromisoformat(day).date(), latest(day)).get(market) or []
    return _clean(rows[0]) if rows else None


def pct(v, sign=True):
    return "—" if v is None else (f"{v * 100:+.1f}%" if sign else f"{v * 100:.1f}%")


def show(row: dict, note: str, market_name: str, day: str) -> None:
    d = row["diagnosis"]
    icon, color = LEVEL_STYLE.get(d["level"], LEVEL_STYLE["資料不足"])
    with st.container(border=True):
        left, right = st.columns([3, 1])
        left.markdown(f"### {icon} {row['name']} `{row['symbol']}`")
        left.markdown(f"<span style='color:{color};font-weight:700;font-size:1.15rem'>{d['level']}</span>"
                      f" &nbsp;·&nbsp; {row.get('industry') or row.get('sector') or ''}", unsafe_allow_html=True)
        right.metric("綜合分數", "—" if row["score"] is None else f"{row['score']:.1f}")
        if note:
            st.caption(note)
        st.write(d["summary"])
        for key in ("technical", "fundamental", "chip"):
            sec = row.get(key)
            if sec and sec.get("score") is not None:
                st.progress(min(max(sec["score"] / 100, 0.0), 1.0), text=f"{SECTION_NAMES[key]}面 {sec['score']:.0f} 分")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**👍 優勢**")
            st.markdown("\n".join(f"- {x['label']}:**{x['value']}**({x['section']})" for x in d["strengths"]) or "- 無")
        with c2:
            st.markdown("**👎 弱點**")
            st.markdown("\n".join(f"- {x['label']}:**{x['value']}**({x['section']})" for x in d["weaknesses"]) or "- 無")
        t = row["technical"].get("metrics") or {}
        f = row["fundamental"].get("metrics") or {}
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("股價", "—" if t.get("price") is None else f"{t['price']:,.2f}", pct(t.get("change_1d")))
        k2.metric("6 個月漲跌", pct(t.get("ret_6m")))
        k3.metric("ROE", pct(f.get("roe"), sign=False))
        k4.metric("本益比", "—" if f.get("pe") is None else f"{f['pe']:.1f}")
        sig = (row["technical"].get("signals") or []) + ((row.get("chip") or {}).get("signals") or [])
        if sig:
            st.markdown(" ".join(f"`{s}`" for s in sig))
        st.caption(f"資料日期 {day}({market_name})")


# ---------------------------------------------------------------- page

cfg = setup()
today = datetime.now(TZ).date().isoformat()

st.title("📈 個股診斷")
st.caption("輸入台股或美股的代號或公司名稱,依技術面、財務面(台股另加籌碼面)判斷是否為績優股。")

params = st.query_params
if "q" not in st.session_state:
    st.session_state.q = params.get("q", "")

with st.form("diag", border=False):
    q = st.text_input("股票代號或公司名稱", key="q", placeholder="例如:台積電 2454 AAPL 輝達(可一次輸入多檔,用空白隔開)")
    go = st.form_submit_button("🔍 開始診斷", type="primary", use_container_width=True)

st.markdown("試試看:" + " ".join(f"[{e}](?q={e})" for e in EXAMPLES))

text = q.strip()
if text and (go or params.get("q") == text):
    st.query_params["q"] = text
    snap = latest(today)
    known = {s: n for m in cfg.markets.values() for s, n in m.stocks.items()}
    resolver = Resolver(tw_list(today), cfg.us_aliases, known=known)
    queries = parse_queries(text)[:10]
    for item in queries:
        res = resolver.resolve(item)
        if res.error or res.market not in cfg.markets:
            with st.container(border=True):
                st.markdown(f"### ❔ {item}")
                st.write((res.error or "目前只支援台股與美股") + "。台股可輸入代號(例如 2330),美股可輸入代號或英文名稱。")
            continue
        with st.spinner(f"正在診斷 {res.name}({res.symbol})… 第一次約 10–20 秒"):
            try:
                row = diagnose(res.market, res.symbol, res.name, today)
            except Exception as exc:  # 資料來源暫時無法連線
                row = None
                st.error(f"{res.name}({res.symbol}):資料來源暫時無法連線,請稍後再試。({exc})")
                continue
        if row is None:
            st.warning(f"{res.name}({res.symbol}):沒有取得資料。")
            continue
        show(row, res.note, cfg.markets[res.market].name, today)
    if len(parse_queries(text)) > 10:
        st.info("一次最多診斷 10 檔,其餘請分批輸入。")

with st.expander("怎麼判斷的?"):
    st.markdown(f"""
- **績優股**:通過所有必要條件,且綜合分數 ≥ {cfg.min_score:g}。
- **觀察**:綜合分數 ≥ {cfg.min_score - 10:g},或分數達標但有未通過的條件。
- **不符合**:其餘。
- 必要條件:成交金額足夠、ROE ≥ 5%、沒有虧損、負債比不過高、股價在年線之上。
- 台股綜合分數 = 技術 35% + 財務 45% + 籌碼 20%;美股 = 技術 45% + 財務 55%。
- 資料來源:Yahoo Finance(股價、財務)、FinMind(台股法人買賣超、融資、外資持股)。結果僅供研究參考,不構成投資建議。
""")
