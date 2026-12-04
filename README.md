# 台股 / 美股績優選股(`stock_screener`)

每個交易日自動抓 Yahoo Finance 的日 K 與財務資料,依**技術指標**與**財務指標**(台股另加**籌碼指標**)各算一個 0–100 分,先淘汰不符必要條件的股票,再依綜合分數選出台股、美股各前 10 檔精選股;設定 `ANTHROPIC_API_KEY` 時,由 Claude 撰寫市場總結與每檔精選股的點評(只根據數據,不編造新聞或目標價)。

另有**個股診斷**:輸入任何台股或美股的代號或公司名稱(例如 `2330 聯發科 AAPL 輝達`),用同一套規則判斷是否為績優股,並列出優勢、弱點與未通過的條件。

## 運作流程

```
config/stock_screener.yaml(選股範圍、權重、門檻)
        │
        ▼
Yahoo Finance:2 年日 K(含大盤 ^TWII / ^GSPC)+ 財務資料(快取 3 天,data/stock_screener/fundamentals.json)
FinMind(台股):三大法人買賣超、融資融券、外資持股比例(近 50 天)
        │
        ▼
技術面分數                         財務面分數                       籌碼面分數(台股)
  均線多頭排列 MA20/60/120、MA60 斜率    ROE、營益率、毛利率               外資 20 日買賣超 / 成交量
  6 個月動能、3 個月相對大盤強弱          營收 / 盈餘年增率                 投信 20 日買賣超 / 成交量
  RSI(14)、MACD 柱狀體、KD(9,3,3)        負債比、流動比、自由現金流殖利率   近 10 日法人買超天數
  距 52 週高點、量能(5 日 / 60 日均量)   本益比、PEG、現金殖利率           外資持股比例變化、融資餘額變化
        │
        ▼
必要條件:成交金額、ROE ≥ 5%、EPS > 0、負債比 ≤ 250%(金融股除外)、股價在年線之上
        │
        ▼
綜合分數:台股 = 技術 × 0.35 + 財務 × 0.45 + 籌碼 × 0.20;美股 = 技術 × 0.45 + 財務 × 0.55
→ 門檻 60 分 → 每個市場前 10 檔
        │
        ▼(選用)Claude:市場總結 + 每檔點評
        ▼
reports/stocks/YYYY-MM-DD.md / .json、GitHub Pages
```

- 每個指標以線性映射換成 0–1:數值 ≤ `bad` 得 0、≥ `good` 得滿分(本益比、負債比這類越低越好的指標,`bad` 大於 `good`)。RSI、MACD、KD、均線排列用固定的評分曲線,例如 RSI 55–70 滿分、> 80 視為過熱扣分。
- 缺資料的指標不計入,只降低該面向的「資料涵蓋率」;財務資料涵蓋率低於 50% 的股票不列入精選。
- 金融股(Yahoo 產業為 Financial Services)不計負債比、流動比、自由現金流與毛利率。
- 訊號標籤:均線多頭排列、MACD / KD 黃金交叉、接近 52 週新高、量增、強於大盤、RSI 過熱、跌破季線;籌碼:外資 / 投信連買 N 日、土洋同買、融資大增、外資大賣。

## 籌碼面(台股)

資料來自 [FinMind](https://finmindtrade.com/) 免費資料集(每檔約 3 次請求)。買賣超以「20 日買賣超股數 ÷ 同期成交量」計算,股本大小不同的股票也能比較;融資餘額減少代表籌碼較安定,得分較高。

- FinMind 免金鑰每小時約 300 次請求。建議到 finmindtrade.com 免費註冊,把 API token 設成 repo secret `FINMIND_TOKEN`(Settings → Secrets and variables → Actions),上限會提高。
- 若請求次數用完,選股範圍內取得籌碼資料的股票不到 80% 時,該次台股綜合分數**全部不計籌碼面**(報告與網頁會註明),避免有的股票有籌碼分數、有的沒有而無法比較。
- 大戶持股分布(集保)需要 FinMind 付費等級,目前未納入。

## 個股診斷

輸入一或多檔股票的代號或名稱(空白或逗號分隔):

| 輸入 | 解析為 |
|---|---|
| `2330`、`2330.TW`、`台積電`、`臺積電` | 2330.TW(上市) |
| `5274`、`信驊` | 5274.TWO(上櫃自動判斷) |
| `聯發`(部分名稱) | 2454.TW 聯發科;有多個相似名稱時列出其他候選 |
| `AAPL`、`apple`、`microsoft` | 美股代號(英文名稱以 Yahoo 搜尋) |
| `輝達`、`蘋果` | 美股中文名稱,對照設定檔的 `us_aliases`(可自行新增) |

判定(與每日選股同一套規則):

- **績優股**:通過所有必要條件,且綜合分數 ≥ 60(每日精選 = 績優股中分數最高的 10 檔)
- **觀察**:分數 ≥ 50,或分數達標但有未通過的必要條件
- **不符合**:其餘;**資料不足**:沒有足夠資料可評分

每檔會列出綜合與各面向分數、勝過選股範圍內多少比例的股票、最多 5 項優勢與弱點(附原始數值),以及技術與籌碼訊號。

四種用法:

1. **即時診斷網站**(給一般使用者,不需要 GitHub 帳號或任何設定):打開網址、輸入代號或名稱、按「🔍 開始診斷」,約 10–20 秒出結果,任何台股或美股都可以。網址可直接帶股票分享,例如 `https://stock-screener.streamlit.app/?q=台積電 AAPL`。程式是 repo 根目錄的 `app.py`(Streamlit),部署方式見下方〈部署即時診斷網站〉。
2. **網頁**「個股診斷」分頁:「診斷」立即顯示每日選股範圍內與診斷過的股票;「⚡ 即時診斷」按鈕與每張卡片的「用最新資料重新診斷」會連到上面的即時診斷網站(網址設定在 `config/stock_screener.yaml` 的 `diagnose_app_url`)。網址可分享,例如 `…/#diag=2330 AAPL`。
3. **GitHub Actions**(管理者):Actions →「個股診斷」→ Run workflow,在「股票」欄輸入代號或名稱。結果會顯示在該次執行的 Summary,並存進 `reports/stocks/diagnoses.json`、重新發布網頁;之後每天的選股排程也會自動更新這些股票的診斷。
4. **命令列**:`python -m stock_screener diagnose 2330 聯發科 AAPL 輝達`(加 `--save` 存進網頁用的診斷紀錄,`--json` 輸出 JSON)。

### 部署即時診斷網站(一次性,免費)

1. 到 [share.streamlit.io](https://share.streamlit.io) 用 GitHub 登入,按 **Create app** →「Deploy a public app from GitHub」。
2. Repository 選 `frk618-ship-it/stock-screener`,Branch `main`,Main file path `app.py`。
3. App URL 填 `stock-screener`(得到 `https://stock-screener.streamlit.app`;若被占用,改用其他名稱並同步修改 `diagnose_app_url`)。
4. Advanced settings → Python 3.12;Secrets 可選填 `FINMIND_TOKEN = "…"`(提高台股籌碼資料的請求上限)。按 Deploy。

之後 push 到 main 會自動更新。同一檔股票的結果快取 1 小時。本機測試:`streamlit run app.py`。

## 使用方式

```bash
pip install -r requirements.txt

python -m stock_screener run                 # 台股 + 美股,輸出 reports/stocks/
python -m stock_screener run --market tw     # 只跑台股
python -m stock_screener run --no-llm --site site/stocks   # 不呼叫 Claude,同時輸出網頁
python -m stock_screener run --no-chips      # 不抓台股籌碼資料
python -m stock_screener diagnose 2330 聯發科 AAPL 輝達   # 個股診斷
python -m stock_screener explain 2330.TW     # 查看單一股票在最近一次結果中的評分細節
python -m stock_screener site -o site/stocks # 用最近一次結果產生網頁
```

網頁(GitHub Pages 的 `https://<帳號>.github.io/<repo>/`,`/stocks/` 也導向同一頁;第一次請到 repo 的 Settings → Pages,把 Source 設為「GitHub Actions」):每個市場的精選股卡片(技術 / 財務 / 籌碼分數、關鍵指標、訊號、AI 點評)、可排序與搜尋的完整排名(含未入選原因,點股票名稱可看診斷)、近期入選紀錄與連續入選次數,以及「個股診斷」分頁。

## 每日自動執行(GitHub Actions)

`.github/workflows/stock-screener.yml`:週一至週五台灣時間 06:41(美股收盤後)執行,commit 報告後重新發布網站。手動執行可指定市場或不呼叫 Claude。Claude 點評需要在 repo 的 Settings → Secrets and variables → Actions 設定 `ANTHROPIC_API_KEY`;模型可用 `STOCK_SCREENER_MODEL` 環境變數或 `--model` 指定。台股籌碼建議設定 `FINMIND_TOKEN`(見上方〈籌碼面〉)。

`.github/workflows/diagnose.yml`:手動執行的「個股診斷」(見上方)。

## 設定(`config/stock_screener.yaml`)

| 項目 | 說明 |
|---|---|
| `markets.<key>.stocks` | 選股範圍。預設台股為台灣 50 成分股、美股為 50 檔大型股;台股上市加 `.TW`、上櫃加 `.TWO` |
| `weights` / `min_score` / `top_n` | 綜合分數權重、入選門檻、每個市場的精選檔數 |
| `filters` | 必要條件(設為 0 或刪除即關閉) |
| `technical` / `fundamental` / `chip` | 每個指標的權重與 `bad` / `good` 門檻 |
| `market_overrides` | 個別市場覆寫權重與門檻,例如台股加入籌碼面權重、本益比與殖利率標準 |
| `us_aliases` | 個股診斷用的美股中文名稱對照(台股名稱自動查詢) |

## 開發

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

測試使用合成的 K 線與假的資料來源 / Claude client,不需要網路或金鑰。

## 注意事項

- 台股代號與名稱清單快取在 `data/stock_screener/tw_stocks.json`(每 7 天更新,不含興櫃股票)。
- 財務資料來自 Yahoo Finance(最近一季年增率、TTM 比率),可能有延遲或缺漏,請以公司公告為準;`-KY` 等以外幣編製財報的股票不計自由現金流殖利率。
- 分數為**相對排序**:大盤走弱時精選股也可能在季線之下,請搭配「訊號」與個股細節判斷。
- GitHub Pages 是公開網址(已設 robots.txt 禁止搜尋引擎收錄),選股結果任何拿到網址的人都看得到。
- 結果僅供研究參考,不構成任何投資建議。
