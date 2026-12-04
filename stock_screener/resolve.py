"""把使用者輸入的股票代號或公司名稱轉成 Yahoo 代號與市場。

- 台股:代號(2330、00878、2330.TW)或名稱(台積電、臺積電、聯發)以 FinMind 的上市櫃清單比對,
  上市加 .TW、上櫃加 .TWO;清單快取在 data/stock_screener/tw_stocks.json,每 7 天更新。
- 美股:代號直接使用;英文名稱用 Yahoo 搜尋;中文名稱查設定檔的 ``us_aliases``。
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

SPLIT = re.compile(r"[,\s,、;;/|]+")
TW_CODE = re.compile(r"^(\d{4,6}[A-Z]?)(?:\.(TW|TWO))?$", re.I)
US_TICKER = re.compile(r"^[A-Z]{1,5}(?:[-.][A-Z]{1,2})?$")
CJK = re.compile(r"[㐀-鿿]")


def parse_queries(text: str | list[str]) -> list[str]:
    parts = text if isinstance(text, list) else [text]
    out: list[str] = []
    for p in parts:
        for tok in SPLIT.split(str(p)):
            tok = tok.strip().strip("()()[]「」")
            if tok and tok not in out:
                out.append(tok)
    return out


def norm_name(s: str) -> str:
    return re.sub(r"[\s\-_*()()]", "", s).replace("臺", "台").upper()


@dataclass
class Resolved:
    query: str
    symbol: str | None = None
    name: str = ""
    market: str | None = None          # "tw" / "us"
    note: str = ""                     # 例如「另有相似名稱:…」
    error: str = ""
    alternatives: list[str] = field(default_factory=list)


def yahoo_search(q: str, timeout: float = 15) -> list[dict]:
    url = ("https://query2.finance.yahoo.com/v1/finance/search?"
           + urllib.parse.urlencode({"q": q, "quotesCount": 8, "newsCount": 0}))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read()).get("quotes") or []


def load_tw_list(cache: Path | None, fetch: Callable[[], list[dict]] | None,
                 today: date | None = None, max_age_days: int = 7) -> list[list[str]]:
    """``[[stock_id, name, "twse"|"tpex", industry], ...]``; cached as compact JSON."""
    today = today or date.today()
    cached = None
    if cache and cache.exists():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            cached = None
    if cached and (today - date.fromisoformat(cached["fetched"])).days < max_age_days:
        return cached["stocks"]
    if fetch is None:
        return cached["stocks"] if cached else []
    try:
        rows = fetch()
    except Exception as exc:
        log.warning("台股清單更新失敗:%s", exc)
        return cached["stocks"] if cached else []
    seen: dict[str, list[str]] = {}
    for r in rows:
        if r.get("type") not in ("twse", "tpex"):
            continue                                    # 興櫃:Yahoo 多半沒有資料
        sid = str(r["stock_id"])
        ind = str(r.get("industry_category") or "")
        if sid not in seen:
            seen[sid] = [sid, str(r["stock_name"]), r["type"], ind]
        elif seen[sid][3] in ("", "電子工業") and ind not in ("", "電子工業"):
            seen[sid][3] = ind                          # 同一檔有多筆產業時,取較細的分類
    stocks = sorted(seen.values())
    if cache and stocks:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"fetched": today.isoformat(), "stocks": stocks}, ensure_ascii=False,
                                    separators=(",", ":")), encoding="utf-8")
    return stocks or (cached["stocks"] if cached else [])


class Resolver:
    def __init__(self, tw_stocks: list[list[str]], us_aliases: dict[str, str] | None = None,
                 search: Callable[[str], list[dict]] | None = yahoo_search,
                 known: dict[str, str] | None = None):
        self.tw = {s[0]: s for s in tw_stocks}
        self.tw_names = [(norm_name(s[1]), s) for s in tw_stocks]
        self.us_aliases = {norm_name(k): v.upper() for k, v in (us_aliases or {}).items()}
        self.search = search
        self.known = known or {}                        # symbol -> display name(選股範圍內的股票)

    @staticmethod
    def suffix(kind: str) -> str:
        return ".TW" if kind == "twse" else ".TWO"

    def _tw(self, q: str, s: list[str], note: str = "") -> Resolved:
        return Resolved(q, s[0] + self.suffix(s[2]), s[1], "tw", note)

    def resolve(self, q: str) -> Resolved:
        raw = q.strip()
        up = raw.upper()
        m = TW_CODE.match(up)
        if m:
            code, sfx = m.group(1), m.group(2)
            s = self.tw.get(code)
            if s:
                return self._tw(raw, s)
            if sfx:                                     # 清單沒有但使用者指定了市場
                return Resolved(raw, f"{code}.{sfx}", self.known.get(f"{code}.{sfx}", code), "tw")
            return Resolved(raw, error="找不到這個台股代號(興櫃股票不支援)")

        if CJK.search(raw):
            key = norm_name(raw)
            if key in self.us_aliases:
                sym = self.us_aliases[key]
                return Resolved(raw, sym, self.known.get(sym, raw), "us")
            exact = [s for n, s in self.tw_names if n == key]
            if exact:
                return self._tw(raw, exact[0])
            hits = [s for n, s in self.tw_names if n.startswith(key)] or [s for n, s in self.tw_names if key in n]
            if hits:
                # 選股範圍內的股票優先,其次上市、名稱較短者(「台達」→ 台達電,不是台達化)
                hits.sort(key=lambda s: (s[0] + self.suffix(s[2]) not in self.known, s[2] != "twse", len(s[1]), s[0]))
                alts = [f"{s[1]}({s[0]})" for s in hits[1:6]]
                note = ("另有相似名稱:" + "、".join(alts)) if alts else ""
                r = self._tw(raw, hits[0], note)
                r.alternatives = alts
                return r
            return Resolved(raw, error="找不到這個名稱;美股中文名稱請在設定檔 us_aliases 新增,或改輸入代號")

        # 英文:代號或公司名稱
        quotes: list[dict] = []
        if self.search:
            try:
                quotes = [x for x in self.search(raw) if x.get("quoteType") in ("EQUITY", "ETF")]
            except Exception as exc:
                log.warning("Yahoo 搜尋 %s 失敗:%s", raw, exc)
        sym = up.replace(".", "-") if US_TICKER.match(up) else None
        pick = next((x for x in quotes if x.get("symbol", "").upper() == up), None)
        if pick is None and sym is None:
            pick = next((x for x in quotes if "." not in x.get("symbol", "")), None) or \
                next((x for x in quotes if x.get("symbol", "").upper().endswith((".TW", ".TWO"))), None)
        if pick is not None:
            sym = pick["symbol"].upper()
        if not sym:
            return Resolved(raw, error="找不到這檔股票")
        if sym.endswith((".TW", ".TWO")):
            s = self.tw.get(sym.split(".")[0])
            return self._tw(raw, s) if s else Resolved(raw, sym, sym, "tw")
        if "." in sym:
            return Resolved(raw, error=f"{sym} 不是台股或美股,目前只支援台股與美股")
        name = self.known.get(sym) or (pick or {}).get("shortname") or (pick or {}).get("longname") or sym
        return Resolved(raw, sym, name, "us")

