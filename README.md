# 台股 / 美股績優選股(`stock_screener`)

每個交易日自動抓 Yahoo Finance 的日 K 與財務資料,依**技術指標**與**財務指標**各算一個 0–100 分,先淘汰不符必要條件的股票,再依綜合分數選出台股、美股各前 10 檔精選股;設定 `ANTHROPIC_API_KEY` 時,由 Claude 撰寫市場總結與每檔精選股的點評(只根據數據,不編造新聞或目標價)。

## 運作流程

```
config/stock_screener.yaml(選股範圍、權重、門檻)
        │
        ▼
Yahoo Finance:2 年日 K(含大盤 ^TWII / ^GSPC)+ 財務資料(快取 3 天,data/stock_screener/fundamentals.json)
        │
        ▼
技術面分數                         財務面分數
  均線多頭排列 MA20/60/120、MA60 斜率    ROE、營益率、毛利率
  6 個月動能、3 個月相對大盤強弱          營收 / 盈餘年增率
  RSI(14)、MACD 柱狀體、KD(9,3,3)        負債比、流動比、自由現金流殖利率
  距 52 週高點、量能(5 日 / 60 日均量)   本益比、PEG、現金殖利率
        │
        ▼
必要條件:成交金額、ROE ≥ 5%、EPS > 0、負債比 ≤ 250%(金融股除外)、股價在年線之上
        │
        ▼
綜合分數 = 技術 × 0.45 + 財務 × 0.55 → 門檻 60 分 → 每個市場前 10 檔
        │
        ▼(選用)Claude:市場總結 + 每檔點評
        ▼
reports/stocks/YYYY-MM-DD.md / .json、GitHub Pages
```

- 每個指標以線性映射換成 0–1:數值 ≤ `bad` 得 0、≥ `good` 得滿分(本益比、負債比這類越低越好的指標,`bad` 大於 `good`)。RSI、MACD、KD、均線排列用固定的評分曲線,例如 RSI 55–70 滿分、> 80 視為過熱扣分。
- 缺資料的指標不計入,只降低該面向的「資料涵蓋率」;財務資料涵蓋率低於 50% 的股票不列入精選。
- 金融股(Yahoo 產業為 Financial Services)不計負債比、流動比、自由現金流與毛利率。
- 訊號標籤:均線多頭排列、MACD / KD 黃金交叉、接近 52 週新高、量增、強於大盤、RSI 過熱、跌破季線。

## 使用方式

```bash
pip install -r requirements.txt

python -m stock_screener run                 # 台股 + 美股,輸出 reports/stocks/
python -m stock_screener run --market tw     # 只跑台股
python -m stock_screener run --no-llm --site site/stocks   # 不呼叫 Claude,同時輸出網頁
python -m stock_screener explain 2330.TW     # 查看單一股票在最近一次結果中的評分細節
python -m stock_screener site -o site/stocks # 用最近一次結果產生網頁
```

網頁(GitHub Pages 的 `https://<帳號>.github.io/<repo>/`,`/stocks/` 也導向同一頁;第一次請到 repo 的 Settings → Pages,把 Source 設為「GitHub Actions」):每個市場的精選股卡片(技術 / 財務分數、關鍵指標、訊號、AI 點評)、可排序與搜尋的完整排名(含未入選原因),以及近期入選紀錄與連續入選次數。

## 每日自動執行(GitHub Actions)

`.github/workflows/stock-screener.yml`:週一至週五台灣時間 06:41(美股收盤後)執行,commit 報告後重新發布網站。手動執行可指定市場或不呼叫 Claude。Claude 點評需要在 repo 的 Settings → Secrets and variables → Actions 設定 `ANTHROPIC_API_KEY`;模型可用 `STOCK_SCREENER_MODEL` 環境變數或 `--model` 指定。

## 設定(`config/stock_screener.yaml`)

| 項目 | 說明 |
|---|---|
| `markets.<key>.stocks` | 選股範圍。預設台股為台灣 50 成分股、美股為 50 檔大型股;台股上市加 `.TW`、上櫃加 `.TWO` |
| `weights` / `min_score` / `top_n` | 綜合分數權重、入選門檻、每個市場的精選檔數 |
| `filters` | 必要條件(設為 0 或刪除即關閉) |
| `technical` / `fundamental` | 每個指標的權重與 `bad` / `good` 門檻 |
| `market_overrides` | 個別市場覆寫門檻,例如台股本益比與殖利率標準 |

## 開發

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

測試使用合成的 K 線與假的資料來源 / Claude client,不需要網路或金鑰。

## 注意事項

- 財務資料來自 Yahoo Finance(最近一季年增率、TTM 比率),可能有延遲或缺漏,請以公司公告為準;`-KY` 等以外幣編製財報的股票不計自由現金流殖利率。
- 分數為**相對排序**:大盤走弱時精選股也可能在季線之下,請搭配「訊號」與個股細節判斷。
- GitHub Pages 是公開網址(已設 robots.txt 禁止搜尋引擎收錄),選股結果任何拿到網址的人都看得到。
- 結果僅供研究參考,不構成任何投資建議。
