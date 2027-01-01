#!/usr/bin/env python3
"""增量抓取沪深交易所 ETF 每日份额，更新 index.html 内嵌数据。"""

import json
import math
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

HTML_PATH = Path(__file__).resolve().parent.parent / "index.html"
DATA_MARK = "const {raw,names,codes,dates,events,urls,closes}="

SSE_URL = (
    "https://query.sse.com.cn/commonQuery.do?isPagination=true"
    "&pageHelp.pageSize=10000&pageHelp.pageNo=1&pageHelp.beginPage=1"
    "&pageHelp.cacheSize=1&pageHelp.endPage=1"
    "&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE={date}"
)
SZSE_REPORTS = (("www.szse.cn", "scsj_fund_jjgm"), ("fund.szse.cn", "fund_jjgm"))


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


def parse_sse(payload, ds):
    rows = payload.get("result")
    if not isinstance(rows, list) or payload.get("actionErrors"):
        raise ValueError("上交所报表异常")
    if any(row.get("STAT_DATE") != ds for row in rows):
        raise ValueError("上交所报表日期不符")
    return {
        str(x["SEC_CODE"]).strip(): round(float(str(x["TOT_VOL"]).replace(",", "")) / 10000, 8)
        for x in rows if x.get("SEC_CODE") and x.get("TOT_VOL") is not None
    }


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
                    return parse_sse(r.json(), ds)
            except Exception:
                pass
            if attempt == 2:
                self._new_session()
            time.sleep(1.0 * attempt)
        j = curl_get_json(url, {"User-Agent": UA, "Referer": "https://www.sse.com.cn/",
                                "Cookie": "; ".join(f"{k}={v}" for k, v in self.session.cookies.items())})
        if isinstance(j, dict):
            try:
                return parse_sse(j, ds)
            except (KeyError, TypeError, ValueError):
                pass
        return None


def fetch_szse_report(code, start, end, host, catalog):
    """深市基金规模报表 current_size(万份) -> 亿份，返回 {date: 亿份}。"""
    url = f"https://{host}/api/report/ShowReport/data"
    headers = {"User-Agent": UA, "Referer": f"https://{host}/"}
    sess = requests.Session()
    sess.headers.update(headers)
    out = {}
    page, pages = 1, 1
    while page <= pages:
        params = {"SHOWTYPE": "JSON", "CATALOGID": catalog, "TABKEY": "tab1",
                  "txtDm": code, "txtStart": start, "txtEnd": end, "PAGENO": str(page)}
        if catalog == "scsj_fund_jjgm":
            params["jjlb"] = "ETF"
        blocks = None
        for attempt in range(1, 3):
            try:
                r = sess.get(url, params=params, timeout=10)
                r.raise_for_status()
                blocks = r.json()
                break
            except Exception:
                time.sleep(0.8 * attempt)
        if not blocks:
            blocks = curl_get_json(url + "?" + requests.compat.urlencode(params), headers)
        if not isinstance(blocks, list) or not blocks:
            return None
        meta = blocks[0].get("metadata", {})
        pages = int(meta.get("pagecount", 1) or 1)
        for row in blocks[0].get("data", []):
            d, cs = row.get("size_date"), row.get("current_size")
            if d and cs and str(row.get("fund_code", "")).strip() == code:
                out[d[:10]] = round(float(str(cs).replace(",", "")) / 10000.0, 8)
        page += 1
        time.sleep(0.15)
    return out


def fetch_szse_code(code, start, end):
    for host, catalog in SZSE_REPORTS:
        try:
            result = fetch_szse_report(code, start, end, host, catalog)
            if result:
                return result
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return None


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


def fetch_closes(code, start, end):
    """取未复权日收盘价，缺失时按相同日期尝试腾讯日线。"""
    market = "1" if code.startswith("5") else "0"
    params = dict(secid=market+"."+code, fields1="f1,f2,f3", fields2="f51,f53",
                  klt=101, fqt=0, beg=start.replace("-", ""), end="20500101", lmt=1000000)
    out = {}
    try:
        r = requests.get("https://push2his.eastmoney.com/api/qt/stock/kline/get",
                         params=params, headers={"User-Agent": UA}, timeout=7)
        data = r.json()["data"]
        if data["code"] == code:
            for line in data["klines"]:
                d, value = line.split(",")[:2]
                price = float(value)
                if math.isfinite(price) and price > 0:
                    out[d] = price
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    if start in out and end in out:
        return out
    symbol = ("sh" if market == "1" else "sz") + code
    left = date.fromisoformat(start)
    while left <= date.fromisoformat(end):
        right = min(left + timedelta(days=800), date.fromisoformat(end))
        try:
            r = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                             params={"param": f"{symbol},day,{left},{right},640,"},
                             headers={"User-Agent": UA}, timeout=7)
            for row in r.json()["data"][symbol]["day"]:
                price = float(row[2])
                if math.isfinite(price) and price > 0:
                    out.setdefault(row[0], price)
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
            pass
        left = right + timedelta(days=1)
    return out


def fill_closes(data, warnings):
    dates, codes = data["dates"], data["codes"]
    rows = data.setdefault("closes", [])
    before = len(rows)
    rows.extend([None] * len(codes) for _ in range(len(dates) - before))
    changed = len(rows) != before
    # 回查近期缺价，不因停牌日反复请求多年历史。
    for i, code in enumerate(codes):
        missing = [j for j in range(max(0, before-10), len(dates))
                   if data["raw"][j][i] is not None and rows[j][i] is None]
        if not missing:
            continue
        prices = fetch_closes(code, dates[missing[0]], dates[missing[-1]])
        for j in missing:
            if dates[j] in prices:
                rows[j][i] = prices[dates[j]]
                changed = True
        if rows[-1][i] is None:
            warnings.append(f"{code} 缺 {dates[-1]} 收盘价")
    return changed


def load_html(path):
    text = path.read_text(encoding="utf-8")
    pos = text.index(DATA_MARK) + len(DATA_MARK)
    data, end = json.JSONDecoder().raw_decode(text[pos:])
    return text, pos, pos + end, data


def collect(codes, last, today):
    sse_codes = [c for c in codes if c.startswith("5")]
    szse_codes = [c for c in codes if c.startswith("1")]

    # 包含最后一个已知交易日，用来识别返回空表的异常接口。
    start_dt = date.fromisoformat(last)
    start_s, today_s = start_dt.isoformat(), today.isoformat()
    print(f"抓取区间 {start_s} ~ {today_s}")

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

    warnings = []
    if failed_days:
        warnings.append("沪市请求失败 " + "、".join(failed_days))
    known = {last} | {d for rows in series.values() for d in rows if last < d <= today_s}
    for c in sse_codes:
        missing = known - series[c].keys()
        if missing:
            fb = fetch_radar_fallback(c, start_dt.year, today.year)
            for d in missing & fb.keys():
                series[c][d] = fb[d]
                warnings.append(f"{c} {d} 使用 Radar 存档")
    for market, members in [("沪市", sse_codes), ("深市", szse_codes)]:
        absent = [c for c in members if last not in series[c]]
        if absent:
            warnings.append(f"{market}未返回 {last} 的 " + "、".join(absent))
    return series, warnings


def append_complete(data, series, today_s, warnings):
    codes, dates, raw = data["codes"], data["dates"], data["raw"]
    cand = sorted({d for c in codes for d in series[c] if dates[-1] < d <= today_s})
    added = []
    for d in cand:
        missing = [c for c in codes if d not in series[c] or
                   not math.isfinite(series[c][d]) or series[c][d] <= 0]
        if missing:
            warnings.append(f"{d} 待补 " + "、".join(missing))
            break  # 不跨过未集齐的交易日，否则下次增量会永久漏掉它
        row = [series[c][d] for c in codes]
        prev = raw[-1]
        for i, (v, p) in enumerate(zip(row, prev)):
            if p and (v / p > 1.25 or v / p < 0.8):
                msg = (f"⚠️ {codes[i]}({data['names'][i]}) {d} 份额变动 {v / p:.4f}x "
                       f"({p} -> {v} 亿份)，请核实是否发生份额折算并补充 events 系数")
                print(msg)
                warnings.append(msg)
                summary = os.environ.get("GITHUB_STEP_SUMMARY")
                if summary:
                    with open(summary, "a", encoding="utf-8") as f:
                        f.write(msg + "\n")
        dates.append(d)
        raw.append(row)
        added.append(d)
    return added


def write_status(path, data, added, warnings, failed=False):
    status = path.with_name("status.json")
    recent = json.loads(status.read_text(encoding="utf-8"))["recent"] if status.exists() else []
    run = {
        "time": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "date": data["dates"][-1], "added": len(added),
        "state": "error" if failed else "warning" if warnings else "ok",
        "notes": warnings,
    }
    print(run)
    snapshot = {"recent": [run, *recent[:19]], "codes": data["codes"], "events": data["events"],
                "closes": data["closes"][-32:], "dates": data["dates"][-32:], "raw": data["raw"][-32:]}
    temp = status.with_suffix(".json.tmp")
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
                    encoding="utf-8")
    temp.replace(status)


def update(path):
    text, js, je, data = load_html(path)
    dates = data["dates"]
    today = datetime.now(CN_TZ).date()
    series, warnings = collect(data["codes"], dates[-1], today)
    added = append_complete(data, series, today.isoformat(), warnings)

    prices_changed = fill_closes(data, warnings)
    if not added and not prices_changed:
        print("无新数据，index.html 保持不变")
        write_status(path, data, added, warnings)
        return

    text = text[:js] + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + text[je:]
    last_new = dates[-1]
    sub = f"{dates[1].replace('-', '.')} 至 {last_new.replace('-', '.')}　共 {len(dates) - 1:,} 个交易日"
    text, n_sub = re.subn(r'(<p id="subtitle">)[^<]*(</p>)', lambda m: m.group(1) + sub + m.group(2), text, count=1)
    text = re.sub(r"txtEnd=\d{4}-\d{2}-\d{2}", f"txtEnd={last_new}", text)
    temp = path.with_suffix(".html.tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)
    write_status(path, data, added, warnings)
    print(f"已新增 {len(added)} 个交易日 {added}，最新日期 {last_new}，共 {len(dates) - 1} 个交易日")


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else HTML_PATH
    try:
        update(path)
    except Exception as exc:
        write_status(path, load_html(path)[-1], [], [f"采集异常（{type(exc).__name__}）"], failed=True)
        raise
