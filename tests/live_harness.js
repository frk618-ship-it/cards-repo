// 由 tests/test_live_js.py 呼叫:讀入 JSON,用 live.js 計算後輸出 JSON
const L = require("../stock_screener/live.js");
let buf = "";
process.stdin.on("data", d => buf += d).on("end", () => {
  const x = JSON.parse(buf);
  const tech = L.technical(x.bars, x.bench, x.spec.technical);
  const ch = L.chip(x.chips, x.bars.map(b => b.volume), x.spec.chip);
  const fund = L.fundamental(x.metrics, x.spec.fundamental, false);
  const tw = x.statements ? L.twMetrics(x.statements) : null;
  const lv = {tw: L.levels(tech.metrics, "tw"), us: L.levels(tech.metrics, "us")};
  process.stdout.write(JSON.stringify({tech, chip: ch, fund, tw, levels: lv}));
});
