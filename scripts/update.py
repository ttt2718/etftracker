#!/usr/bin/env python3
"""增量抓取沪深交易所 ETF 每日份额，更新 index.html 内嵌数据。"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

CN_TZ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

HTML_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "index.html"
DATA_MARK = "const {raw,names,codes,dates,events,urls}="

SSE_URL = (
    "https://query.sse.com.cn/commonQuery.do?isPagination=true"
    "&pageHelp.pageSize=10000&pageHelp.pageNo=1&pageHelp.beginPage=1"
    "&pageHelp.cacheSize=1&pageHelp.endPage=1"
    "&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE={date}"
)
SZSE_URL = "https://fund.szse.cn/api/report/ShowReport/data"


def curl_get_json(url, headers):
    cmd = ["curl", "-s", "--max-time", "25"]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    cmd.append(url)
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=35)
        if out.returncode == 0 and out.stdout.strip():
            return json.loads(out.stdout.decode("utf-8", errors="replace"))
    except Exception:
        pass
    return None


class SSEClient:
    def __init__(self):
        self.session = None
        self._new_session()

    def _new_session(self):
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": "https://www.sse.com.cn/"})
        try:
            s.get("https://www.sse.com.cn/", timeout=15, verify=False)
        except Exception:
            pass
        self.session = s

    def by_date(self, ds):
        """返回 {code: 份额(亿份)}；请求成功但非交易日返回 {}，彻底失败返回 None。"""
        url = SSE_URL.format(date=ds)
        for attempt in range(1, 5):
            try:
                r = self.session.get(url, timeout=15, verify=False)
                if r.text.strip():
                    rows = r.json().get("result", [])
                    return {
                        str(x["SEC_CODE"]).strip(): round(float(str(x["TOT_VOL"]).replace(",", "")) / 10000.0, 8)
                        for x in rows if x.get("SEC_CODE") and x.get("TOT_VOL") is not None
                    }
            except Exception:
                pass
            if attempt == 2:
                self._new_session()
            time.sleep(1.0 * attempt)
        j = curl_get_json(url, {"User-Agent": UA, "Referer": "https://www.sse.com.cn/",
                                "Cookie": "; ".join(f"{k}={v}" for k, v in self.session.cookies.items())})
        if isinstance(j, dict):
            return {
                str(x["SEC_CODE"]).strip(): round(float(str(x["TOT_VOL"]).replace(",", "")) / 10000.0, 8)
                for x in j.get("result", []) if x.get("SEC_CODE") and x.get("TOT_VOL") is not None
            }
        return None


def fetch_szse_code(code, start, end):
    """深市基金规模报表 current_size(万份) -> 亿份，返回 {date: 亿份}。"""
    headers = {"User-Agent": UA, "Referer": "https://fund.szse.cn/"}
    sess = requests.Session()
    sess.headers.update(headers)
    out = {}
    page, pages = 1, 1
    while page <= pages:
        params = {"SHOWTYPE": "JSON", "CATALOGID": "fund_jjgm", "TABKEY": "tab1",
                  "txtDm": code, "txtStart": start, "txtEnd": end, "PAGENO": str(page)}
        blocks = None
        for attempt in range(1, 5):
            try:
                r = sess.get(SZSE_URL, params=params, timeout=15)
                blocks = r.json()
                break
            except Exception:
                time.sleep(0.8 * attempt)
        if not blocks:
            blocks = curl_get_json(SZSE_URL + "?" + requests.compat.urlencode(params), headers)
        if not blocks:
            return None if not out else out
        meta = blocks[0].get("metadata", {})
        pages = int(meta.get("pagecount", 1) or 1)
        for row in blocks[0].get("data", []):
            d, cs = row.get("size_date"), row.get("current_size")
            if d and cs:
                out[d[:10]] = round(float(str(cs).replace(",", "")) / 10000.0, 8)
        page += 1
        time.sleep(0.15)
    return out


def fetch_radar_fallback(code, start_year, end_year):
    """ETF Radar 存档的沪市份额(份)兜底 -> {date: 亿份}。"""
    out = {}
    for y in range(start_year, end_year + 1):
        url = f"https://raw.githubusercontent.com/H-Jett/etf-radar/main/docs/data/series/{code}/{y}.json"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                for d, sh in (r.json().get("shares") or []):
                    if sh:
                        out[d] = round(float(sh) / 1e8, 8)
        except Exception:
            pass
    return out


def load_html(path):
    text = path.read_text(encoding="utf-8")
    pos = text.index(DATA_MARK) + len(DATA_MARK)
    data, end = json.JSONDecoder().raw_decode(text[pos:])
    return text, pos, pos + end, data


def main():
    text, js, je, data = load_html(HTML_PATH)
    codes, dates, raw = data["codes"], data["dates"], data["raw"]
    sse_codes = [c for c in codes if c.startswith("5")]
    szse_codes = [c for c in codes if c.startswith("1")]

    today = datetime.now(CN_TZ).date()
    last_dt = date.fromisoformat(dates[-1])
    start_dt = max(last_dt - timedelta(days=3), date(2018, 1, 1)) if (today - last_dt).days > 20 else last_dt
    start_s, today_s = start_dt.isoformat(), today.isoformat()
    print(f"当前最新日期 {dates[-1]}，北京时间今天 {today_s}，抓取区间 {start_s} ~ {today_s}")

    series = {c: {} for c in codes}
    sse = SSEClient()
    failed_days = []
    cur = start_dt
    while cur <= today:
        if cur.weekday() < 5:
            res = sse.by_date(cur.isoformat())
            if res is None:
                failed_days.append(cur.isoformat())
            else:
                for c in sse_codes:
                    if c in res:
                        series[c][cur.isoformat()] = res[c]
            time.sleep(0.15)
        cur += timedelta(days=1)

    for c in szse_codes:
        res = fetch_szse_code(c, start_s, today_s)
        if res:
            series[c].update(res)
        print(f"深交所 {c}: 取到 {len(res or {})} 天")

    if failed_days:
        print(f"上交所部分日期直抓失败: {failed_days}，尝试 ETF Radar 存档兜底")
        for c in sse_codes:
            fb = fetch_radar_fallback(c, start_dt.year, today.year)
            for d, v in fb.items():
                series[c].setdefault(d, v)

    changed = False
    cand = sorted({d for c in codes for d in series[c] if dates[-1] < d <= today_s})
    added = []
    for d in cand:
        if all(d in series[c] for c in codes):
            row = [series[c][d] for c in codes]
            prev = raw[-1]
            for i, (v, p) in enumerate(zip(row, prev)):
                if p and (v / p > 1.25 or v / p < 0.8):
                    msg = (f"⚠️ {codes[i]}({data['names'][i]}) {d} 份额变动 {v / p:.4f}x "
                           f"({p} -> {v} 亿份)，请核实是否发生份额折算并补充 events 系数")
                    print(msg)
                    summary = os.environ.get("GITHUB_STEP_SUMMARY")
                    if summary:
                        with open(summary, "a", encoding="utf-8") as f:
                            f.write(msg + "\n")
            dates.append(d)
            raw.append(row)
            added.append(d)
            changed = True

    if not changed:
        print("无新数据，index.html 保持不变")
        return

    text = text[:js] + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + text[je:]
    last_new = dates[-1]
    sub = f"{dates[1].replace('-', '.')} 至 {last_new.replace('-', '.')}　共 {len(dates) - 1:,} 个交易日"
    text, n_sub = re.subn(r'(<p id="subtitle">)[^<]*(</p>)', lambda m: m.group(1) + sub + m.group(2), text, count=1)
    text = re.sub(r"txtEnd=\d{4}-\d{2}-\d{2}", f"txtEnd={last_new}", text)
    HTML_PATH.write_text(text, encoding="utf-8", newline="\n")
    print(f"已新增 {len(added)} 个交易日 {added}，最新日期 {last_new}，共 {len(dates) - 1} 个交易日")


if __name__ == "__main__":
    main()
