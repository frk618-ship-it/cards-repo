"""Static page (``site/stocks/index.html``): data embedded, so it works offline and on GitHub Pages."""

from __future__ import annotations

import json
from pathlib import Path

from .report import history

TEMPLATE = Path(__file__).with_name("template.html")


def _js(o) -> str:
    return json.dumps(o, ensure_ascii=False).replace("</", "<\\/")


def render_page(snapshot: dict | None, past: list[dict] | None = None, diagnoses: dict | None = None,
                tw_list: list | None = None, aliases: dict | None = None, repo: str = "",
                app_url: str = "") -> str:
    html = TEMPLATE.read_text(encoding="utf-8")
    for key, val in (("/*__DATA__*/null", snapshot), ("/*__HISTORY__*/[]", past or []),
                     ("/*__DIAG__*/{}", diagnoses or {}), ("/*__TWLIST__*/[]", tw_list or []),
                     ("/*__ALIASES__*/{}", aliases or {}), ('/*__REPO__*/""', repo or ""),
                     ('/*__APP__*/""', app_url or "")):
        html = html.replace(key, _js(val), 1)
    return html


def write_site(snapshot: dict | None, out_dir: Path, reports_dir: Path | None = None, diagnoses: dict | None = None,
               tw_list: list | None = None, repo: str = "", aliases: dict | None = None,
               app_url: str = "") -> Path:
    """``tw_list`` and ``aliases`` let the page turn company names into codes for the 個股診斷 tab."""
    out_dir.mkdir(parents=True, exist_ok=True)
    past = history(reports_dir) if reports_dir and reports_dir.exists() else []
    page = out_dir / "index.html"
    tw = [s[:3] for s in (tw_list or [])]                     # 不需要產業別,網頁小一點
    page.write_text(render_page(snapshot, past, diagnoses, tw, aliases, repo, app_url), encoding="utf-8")
    return page
