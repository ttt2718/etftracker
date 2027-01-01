# 14只ETF每日份额跟踪

在线页面（GitHub Pages）：<https://ttt2718.github.io/etftracker/>

追踪 14 只宽基/金融 ETF（上证50、沪深300、创业板指、科创50、中证500、中证1000、上证180金融）自 2018 年以来的每日基金份额（亿份），支持折算份额、原始份额、每日增减切换、区间缩放和 CSV 导出。完整历史内嵌在 `index.html` 中，可离线查看。

## 数据多久更新

跟踪的是清算后披露的**每日基金份额**，盘中价格和成交量不能代替申购、赎回后的份额。见[上交所 ETF 规模说明](https://www.sse.com.cn/market/funddata/volumn/etfvolumn/)。

- 标题下的日期范围以最后一个集齐 14 只基金的交易日为准。展开采集记录可查看最近 20 次运行的北京时间、数据截止日、缺失代码和异常。
- 在线页面打开时、前台每 5 分钟及离开超过 1 分钟再返回时检查 `status.json`。点击“检查更新”立即读取已发布的结果。交易所披露、Actions 排队和静态站点缓存都会影响可见时间。
- 新数据会同步到图表、增减值与 CSV。预设区间跟随最新日，自定义日期保持原样。检查失败保留当前数据。
- 双击本地 HTML 默认离线，点“联网检查”后才会从项目公开仓库同步到当前页面。快照只含最近 32 个交易日。旧页面与快照没有重叠、基金列表或折算规则变化时，需重新打开最新版 HTML。

## 每日自动更新（参考 etf-radar 模式）

借鉴 [`H-Jett/etf-radar`](https://github.com/H-Jett/etf-radar)（及 [`kod0212/ETFRadar`](https://github.com/kod0212/ETFRadar) 的增量抓取思路）的“静态页面 + GitHub Actions 定时采集 + 提交回仓库”架构：

1. `.github/workflows/update.yml` 每天计划在北京时间 **00:13、07:13、09:37、17:43、19:17、21:23** 运行。也可在 Actions 页面选 `main` 手动运行。
2. `scripts/update.py` 从上次截止日开始增量抓取，先用已知交易日识别异常空表。
   - **上交所**：`query.sse.com.cn` ETF 规模接口（带 Cookie 会话、重试与 `curl` 兜底，万份→亿份），失败时用 ETF Radar 公开存档兜底；
   - **深交所**使用 `www.szse.cn` 的 `scsj_fund_jjgm` 报表，失败再查 `fund.szse.cn` 的 `fund_jjgm` 报表（`current_size` 万份→亿份）。
3. 按日追加到 `index.html`。一旦某个日期仅有部分基金数据，就停止追加，下次从缺口继续。若单日份额比值超过 1.25 或低于 0.8，运行摘要提示核对折算。
4. 每次采集都更新 `status.json`，无新增也保留记录。工作流用机器人账号提交到 `main`。页面优先读同站快照，项目 Pages 上读取失败或记录超过 12 小时未更新时再查 GitHub 原始文件。

> 提示：GitHub 对连续 60 天无活动的公开仓库会暂停定时 workflow；届时在 Actions 页面手动触发一次或任意推送即可恢复。

## 本地手动更新

```bash
pip install requests
python scripts/update.py
```

## 份额折算事件维护

页面“折算份额”通过内嵌数据中的 `events`（`[基金序号, 生效日期, 折算系数]`）回溯调整历史份额。若某只 ETF 日后公告份额合并/拆分，自动脚本仍会记录真实原始份额，但需在 `index.html` 的 `events` 与 `urls` 中补充折算系数及公告链接，折算曲线才会连续。
