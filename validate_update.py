"""Validate live 00406A refresh in a disposable copy before an optional private update."""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from math import isclose
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zoneinfo import ZoneInfo

from monitor_v3 import dated, number
from research import HORIZONS

ROOT = Path(__file__).resolve().parent
SCRIPTS = ("fetch.py", "monitor_v3.py", "research.py")
FRONTEND = ("index.html", "contract-input.html", "monitor-v3.js")
REQUIRED_LEGACY = {"options", "futures", "institutions", "index", "00406A", "fund_history"}
REQUIRED_V3 = {"fund", "listed_quotes", "otc_quotes", "listed_institutions", "otc_institutions",
               "calendar", "official_history", "futures_institutions"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def data_date(value, label):
    d = dated(value)
    require(d <= datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y%m%d"), f"{label}：資料日期在未來")
    return d


def verify_sources(legacy, payload):
    for section, keys in ((legacy["sources"], REQUIRED_LEGACY), (payload["status"], REQUIRED_V3)):
        for key in sorted(keys):
            source = section.get(key, {})
            require(source.get("ok") is True, f"{key}：{source.get('error', '缺少成功狀態')}")
    for key, source in payload["status"].items():
        if source.get("date"):
            data_date(source["date"], key)


def validate_snapshot(data):
    payload = read(data/"v3.json")
    cache = read(data/"v3-cache.json")
    verify_sources(read(data/"status.json"), payload)
    d = data_date(payload["date"], "持股")
    require(d == data_date(payload["status"]["fund"]["date"], "基金來源"), "基金來源與畫面日期不一致")
    require(d == max(cache["holdings"]), "畫面並非最新完整持股")
    holdings = cache["holdings"][d]
    summary = read(data/"00406A-summary.json")
    if summary["date"] == d:
        require(summary["stock_count"] == len(holdings), "同日基金摘要與完整持股檔數不一致")
    rows = {row["code"]: row for row in payload["stocks"] if row["shares"] > 0}
    require(len(rows) == sum(row["shares"] > 0 for row in payload["stocks"]), "最新持股有重複代號")
    require(bool(holdings) and rows.keys() == holdings.keys(), "最新持股檔數或代號不一致")
    require(all(rows[k]["shares"] == r["shares"] for k, r in holdings.items()), "最新持股股數不一致")
    require(payload["coverage"].get(d) == [len(rows), len(rows)], "基金資料日的成交及法人覆蓋不足")
    totals = []
    for code, row in rows.items():
        q = [cache[k].get(d, {}).get(code) for k in ("listed_quotes", "otc_quotes")]
        institutions = [cache[k].get(d, {}).get(code) for k in ("listed_institutions", "otc_institutions")]
        q = [record for record in q if record is not None]
        institutions = [record for record in institutions if record is not None]
        require(len(q) == len(institutions) == 1, f"{code}：無法唯一配對同日成交與法人")
        for key in ("close", "amount", "total", "foreign", "trust", "dealer"):
            expected = (q if key in ("close", "amount") else institutions)[0].get(key)
            require(number(expected) is not None and row.get(key) == expected, f"{code}：{key} 與同日來源不符")
        require(row["close"] > 0 and row["amount"] > 0, f"{code}：成交價格或金額無效")
        totals.append(row["total"] * row["close"])
    days = payload["days"]
    dates = [data_date(row["date"], "研究") for row in days]
    require(bool(dates) and dates == sorted(set(dates)) and d in dates, "研究交易日缺漏或重複")
    require(dates == sorted(k for k in cache["prices"] if dates[0] <= k <= dates[-1]), "研究交易日未和官方日曆對齊")
    require(dates[-1] == payload["status"]["calendar"]["date"], "最新研究日與交易日曆不一致")
    for i, row in enumerate(days):
        start = cache["prices"][dates[i]]
        require(number(start) is not None and start > 0 and row["index"] == start, "收盤指數不符")
        returns = {str(k): (cache["prices"][dates[i+k]]/start-1)*100
                   for k in HORIZONS if i+k < len(dates)}
        require(row["returns"].keys() == returns.keys(), "研究期間缺漏或包含未完成報酬")
        require(all(isclose(row["returns"][k], value, abs_tol=1e-10) for k, value in returns.items()), "報酬計算不符")
    latest = days[dates.index(d)]
    proxy = sum(totals)/sum(row["amount"] for row in rows.values())
    require(isclose(latest["proxy"], proxy, abs_tol=1e-10), "法人代理比率與同日來源不符")
    verify_backtests(payload, data)
    print(f"驗證通過：持股 {d}，配對 {len(rows)}/{len(holdings)} 檔；加權交易日 {len(days)} 日，末日 {dates[-1]}；回測 {len(payload['backtests'])} 列")
    return payload


def verify_backtests(payload, data):
    from research import study

    # Reuse the strategy predicates after independently checking each forward return.
    rows = payload["days"]
    series = {r["date"]: r["index"] for r in rows}
    sc = {r["date"]: {"sc_lots": r["sc"]} for r in rows}
    expiry = {r["date"] for r in rows if r["settlement"]}
    flow = {r["date"]: {"breadth": r["breadth"], "proxy": r["proxy"]} for r in rows}
    funds = {r["date"]: r for r in payload["funds"]}
    rolls = {r["date"]: r["roll"] for r in rows}
    allocations = {r["date"]: [{"shares_per_unit_delta": r["allocation_delta"]}]
                   for r in rows if r["allocation_delta"] is not None}
    expected = study(series, sc, expiry, flow, funds, rolls, allocations)["backtests"]
    require(payload["backtests"] == expected, "回測分組或樣本統計不一致")
    require(any(r["horizon"] == 20 and r["n"] > 0 for r in expected), "缺少可驗證的 20 日回測樣本")
    with (data/"v3-research.csv").open(encoding="utf-8-sig", newline="") as stream:
        actual = [(r["group"], int(r["horizon"]), int(r["n"])) for r in csv.DictReader(stream)]
    require(actual == [(r["group"], r["horizon"], r["n"]) for r in expected], "回測 CSV 與頁面不一致")


def preserve_history(old, new):
    for path in old.glob("history/**/*.json"):
        relative = path.relative_to(old)
        successor = new/relative
        require(successor.is_file(), f"缺少原有歷史檔 {relative}")
        if successor.read_bytes() != path.read_bytes():
            before = read(path).get("rows")
            after = read(successor).get("rows")
            if isinstance(before, list):
                require(isinstance(after, list) and len(after) >= len(before), f"歷史資料筆數減少：{relative}")
    if (old/"v3.json").exists():
        before = read(old/"v3.json")
        after = read(new/"v3.json")
        require(after["date"] >= before["date"], "新持股快照早於原有資料")
        require({r["date"] for r in before["days"]} <= {r["date"] for r in after["days"]}, "回測歷史交易日減少")
        for d, (matched, total) in before["coverage"].items():
            new_matched, new_total = after["coverage"].get(d, (0, 0))
            require(new_matched >= matched and (d == after["date"] or new_total >= total), f"歷史配對減少：{d}")
    before_path = old/"00406A-history16.json"
    if before_path.exists():
        before, after = read(before_path), read(new/before_path.name)
        for key, field in {"legs": "trade_date", "index": "trade_date", "exposure": "trade_date",
                           "settlements": "expiry_date"}.items():
            def dates(rows):
                return {dated(r[field]) for r in rows}
            require(dates(before[key]) <= dates(after[key]), f"既有基金衍生品歷史縮減：{key}")


def browser_check(root, payload):
    from playwright.sync_api import expect, sync_playwright

    handler = partial(SimpleHTTPRequestHandler, directory=root)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
                page = browser.new_page(**playwright.devices["iPhone 13"], locale="zh-TW")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                expect(page.locator("#v3-holdings tbody tr")).to_have_count(len(payload["stocks"]), timeout=15000)
                d = payload["date"]
                expect(page.locator("#v3-coverage")).to_contain_text(f"{d[:4]}/{d[4:6]}/{d[6:]}")
                page.locator("#v3-horizon").select_option("20")
                expect(page.locator("#v3-backtests tbody tr")).to_have_count(
                    sum(r["horizon"] == 20 for r in payload["backtests"]))
                require(not errors, "瀏覽器回報 JavaScript 執行錯誤")
                browser.close()
        finally:
            server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--backfill-days", type=int, default=2)
    parser.add_argument("--private-data-dir", type=Path, help="驗證通過後，更新儲存庫以外的專用私有資料目錄")
    args = parser.parse_args()
    require(args.backfill_days >= 0, "回補日數不可小於零")
    private = args.private_data_dir.resolve() if args.private_data_dir else None
    if private:
        require(not private.is_relative_to(ROOT) and not ROOT.is_relative_to(private), "私有資料目錄必須在專案之外")
        require(not os.environ.get("GITHUB_ACTIONS"), "GitHub Actions 僅執行隔離驗證")
        require(not any((path/".git").is_file() or (path/".git"/"HEAD").is_file() for path in (private, *private.parents)), "私有資料不得寫入 Git 工作區")
    seed = private if private and private.is_dir() else ROOT/"data"
    with TemporaryDirectory(prefix="stock-monitor-update-") as workspace:
        stage = Path(workspace)
        for name in (*SCRIPTS, *FRONTEND):
            shutil.copy2(ROOT/name, stage/name)
        shutil.copytree(seed, stage/"data")
        subprocess.run([sys.executable, "fetch.py"], cwd=stage, check=True)
        subprocess.run([sys.executable, "monitor_v3.py", "--backfill-days", str(args.backfill_days)], cwd=stage, check=True)
        data = stage/"data"
        payload = validate_snapshot(data)
        preserve_history(seed, data)
        if args.browser:
            browser_check(stage, payload)
        if private:
            # Each JSON replacement is atomic. No live data directory is touched on failed validation.
            for path in sorted(data.rglob("*"), key=lambda p: p.name == "v3.json"):
                if not path.is_file():
                    continue
                destination = private/path.relative_to(data)
                contents = path.read_bytes()
                if destination.is_file() and destination.read_bytes() == contents:
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
                    pending = Path(temp.name)
                    try:
                        temp.write(contents)
                        temp.close()
                        pending.replace(destination)
                    finally:
                        pending.unlink(missing_ok=True)



if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"更新驗證失敗：{error}")
