# 14只ETF每日份额跟踪

在线页面（GitHub Pages）：<https://ttt2718.github.io/etftracker/>

追踪 14 只宽基/金融 ETF（上证50、沪深300、创业板指、科创50、中证500、中证1000、上证180金融）自 2018 年以来的每日基金份额（亿份），支持折算份额、原始份额、每日增减切换、区间缩放和 CSV 导出。所有数据内嵌在单个 `index.html` 中，无外部前端依赖。

## 每日自动更新（参考 etf-radar 模式）

借鉴 [`H-Jett/etf-radar`](https://github.com/H-Jett/etf-radar)（及 [`kod0212/ETFRadar`](https://github.com/kod0212/ETFRadar) 的增量抓取思路）的“静态页面 + GitHub Actions 定时采集 + 提交回仓库”架构：

1. `.github/workflows/update.yml` 每天在北京时间 **09:37、17:43、19:17、21:23** 自动运行（也可在 Actions 页面手动 `Run workflow`）。
2. `scripts/update.py` 从上次数据截止日的下一交易日开始增量抓取：
   - **上交所**：`query.sse.com.cn` ETF 规模接口（带 Cookie 会话、重试与 `curl` 兜底，万份→亿份），失败时用 ETF Radar 公开存档兜底；
   - **深交所**：`fund.szse.cn` 基金规模报表 `fund_jjgm` JSON 接口（`current_size` 万份→亿份）。
3. 只有当某一天 14 只基金全部拿到份额时才追加该交易日（幂等，周末/节假日/未发布自动跳过），写回 `index.html` 内嵌 JSON 并同步更新页面日期文本。若单日份额突变超过 ±25% 会在运行摘要中提示核对是否发生份额折算。
4. 有新数据时由 `github-actions[bot]` 提交并推送到 `main`，GitHub Pages（`main` 分支根目录）自动重新发布。

> 提示：GitHub 对连续 60 天无活动的公开仓库会暂停定时 workflow；届时在 Actions 页面手动触发一次或任意推送即可恢复。

## 本地手动更新

```bash
pip install requests
python scripts/update.py
```

## 份额折算事件维护

页面“折算份额”通过内嵌数据中的 `events`（`[基金序号, 生效日期, 折算系数]`）回溯调整历史份额。若某只 ETF 日后公告份额合并/拆分，自动脚本仍会记录真实原始份额，但需在 `index.html` 的 `events` 与 `urls` 中补充折算系数及公告链接，折算曲线才会连续。
