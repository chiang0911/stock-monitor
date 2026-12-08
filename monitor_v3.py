"""Collect and join the dated 00406A sources used by the static dashboard."""
import argparse
import csv
import io
import json
import re
import urllib.request
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from research import change, day, number, study

ROOT = Path("data")
UJU = "https://etf.ujusoft.com/api/fund?etf=00406A"
TWSE = "https://www.twse.com.tw/rwd/zh"
TAIFEX = "https://openapi.taifex.com.tw/v1"
SETTLEMENTS = "https://www.taifex.com.tw/cht/5/optIndxFSP"
SOURCES = {
    "fund": UJU,
    "listed_quotes": "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
    "otc_quotes": "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
    "otc_institutions": "https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading",
    "futures_institutions": f"{TAIFEX}/MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate",
    "settlements": f"{TAIFEX}/FinalSettlementPriceIndexOptions",
}
LABELS = {
    "fund": "基金完整持股與受益權單位", "listed_quotes": "上市成交", "otc_quotes": "上櫃成交",
    "listed_institutions": "上市三大法人", "otc_institutions": "上櫃三大法人",
    "futures_institutions": "臺股期貨三大法人", "settlements": "臺指選擇權官方結算",
    "market_history": "成分股歷史成交與法人", "official_history": "期交所歷史結算日及結算價",
    "calendar": "加權指數交易日及收盤", "holdings_history": "歷史持股異動",
}


def load(path, fallback=None):
    return json.loads(path.read_text()) if path.exists() else fallback


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def request(url, html=False):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.read().decode("utf-8") if html else json.load(response)
        except HTTPError as exc:
            if attempt or not (exc.code == 429 or 500 <= exc.code < 600):
                raise
        except OSError:
            if attempt:
                raise


def dated(value):
    d = day(value)
    if not re.fullmatch(r"\d{8}", d):
        raise ValueError("來源未提供有效資料日期")
    datetime.strptime(d, "%Y%m%d")
    return d


def required_number(value):
    x = number(value)
    if x is None:
        raise ValueError("來源必要數值缺漏")
    return x


def fund_snapshot(doc):
    profile, summary = doc["profile"], doc["summary"]
    if profile["etf_code"] != "00406A":
        raise ValueError("基金代號不符")
    d = dated(summary["as_of_date"])
    if dated(profile["latest_date"]) != d:
        raise ValueError("基金摘要日期不一致")
    stocks = {}
    for row in doc["positions"]:
        code = str(row["stock_code"])
        shares = required_number(row["shares"])
        if row["etf"] != "00406A" or dated(row["as_of_date"]) != d or code in stocks or shares <= 0:
            raise ValueError("持股日期、代號或股數異常")
        stocks[code] = {"code": code, "name": row["stock_name"], "shares": shares,
                        "weight": number(row.get("weight_pct"))}
    if not stocks or len(stocks) != summary["position_count"]:
        raise ValueError("持股回傳不完整")
    funds = {}
    for row in doc["units"]:
        units = required_number(row["units"])
        if units <= 0:
            raise ValueError("受益權單位數異常")
        funds[dated(row["as_of_date"])] = {"units": units}
    return d, stocks, funds


def historical_holdings(latest, stocks, doc, getter):
    """Reverse source events and accept a day only if its reported position count agrees."""
    event_url = "https://etf.ujusoft.com/api/events?etf=00406A&sort=trade_date&dir=desc&limit=200"
    expected = doc["events"]["total"]
    events = {}
    for offset in range(0, expected, 200):
        page = getter(f"{event_url}&offset={offset}")
        if page["offset"] != offset or page["total"] != expected:
            raise ValueError("持股異動分頁在讀取期間更新")
        for r in page["rows"]:
            if r["etf"] != "00406A" or r["event_id"] in events:
                raise ValueError("持股異動分頁出現錯誤代號或重複識別碼")
            events[r["event_id"]] = r
    if len(events) != expected:
        raise ValueError("持股異動分頁不完整")
    counts = {dated(r["trade_date"]): r["position_count"] for r in doc["series"]}
    dates = sorted((d for d in counts if d <= latest), reverse=True)
    by_date = {}
    for r in events.values():
        d = dated(r["trade_date"])
        if d not in counts or d > latest:
            raise ValueError("異動日不在基金持股序列")
        by_date.setdefault(d, []).append(r)
    restored = {}
    cursor = dict(stocks)
    for current, previous in zip(dates, dates[1:]):
        for r in by_date.get(current, ()):
            code = r["stock_code"]
            after = required_number(r["shares_after"])
            before = required_number(r["shares_before"])
            if cursor.get(code, {}).get("shares", 0) != after or before < 0:
                return restored, f"{current} 的股數無法與異動明細核對"
            if before:
                cursor[code] = {"code": code, "name": r["stock_name"], "shares": before, "weight": None}
            else:
                cursor.pop(code, None)
        if len(cursor) != counts[previous]:
            return restored, f"{previous} 的回推檔數與來源不符"
        restored[previous] = {code: {**row, "weight": None} for code, row in cursor.items()}
    return restored, None


def quotes(rows, otc):
    code, volume, amount, close = (
        ("SecuritiesCompanyCode", "TradingShares", "TransactionAmount", "Close") if otc
        else ("Code", "TradeVolume", "TradeValue", "ClosingPrice")
    )
    date_, records = exchange_rows(rows, "Date")
    return date_, {r[code]: {"volume": number(r[volume]), "amount": number(r[amount]), "close": number(r[close])}
                   for r in records}


def exchange_rows(rows, date_field):
    if not isinstance(rows, list) or not rows:
        raise ValueError("來源未回傳行情")
    newest = max(dated(r[date_field]) for r in rows)
    return newest, [r for r in rows if dated(r[date_field]) == newest]


def listed_institutions(doc, expected):
    if doc.get("stat") != "OK" or dated(doc["date"]) != expected or not doc.get("data"):
        raise ValueError("上市法人資料未公布或日期不一致")
    fields = doc["fields"]
    columns = [fields.index(k) for k in ("證券代號", "外陸資買賣超股數(不含外資自營商)",
               "投信買賣超股數", "自營商買賣超股數", "三大法人買賣超股數")]
    foreign_dealers = fields.index("外資自營商買賣超股數")
    rows = {}
    for row in doc["data"]:
        foreign, trust, dealer, total = (number(row[i]) for i in columns[1:])
        external_dealer = number(row[foreign_dealers])
        rows[str(row[columns[0]])] = {
            "foreign": foreign + external_dealer if foreign is not None and external_dealer is not None else None,
            "trust": trust, "dealer": dealer, "total": total,
        }
    return expected, rows


def otc_institutions(rows):
    d, records = exchange_rows(rows, "Date")
    return d, {r["SecuritiesCompanyCode"]: {
        "foreign": number(r["ForeignInvestorsInclude MainlandAreaInvestors-Difference"]),
        "trust": number(r["SecuritiesInvestmentTrustCompanies-Difference"]),
        "dealer": number(r["Dealers-Difference"]), "total": number(r["TotalDifference"])}
        for r in records}


def dated_table(doc, d, fields, columns):
    if str(doc.get("stat", "")).lower() != "ok" or dated(doc.get("date")) != d:
        raise ValueError(f"{d} 行情尚未公布或資料日不符")
    table = next((t for t in doc["tables"] if set(fields).issubset(t.get("fields", ()))), None)
    if not table or not table.get("data"):
        raise ValueError(f"{d} 找不到指定行情表")
    indices = [table["fields"].index(k) if isinstance(k, str) else k for k in columns.values()]
    records = {}
    for row in table["data"]:
        if not row or not re.fullmatch(r"[0-9A-Z]{2,8}", str(row[0])):
            continue
        parsed = {k: number(row[i]) for k, i in zip(columns, indices)}
        if row[0] in records and records[row[0]] != parsed:
            raise ValueError(f"{d} 行情表包含衝突代號 {row[0]}")
        records[row[0]] = parsed
    if not records:
        raise ValueError(f"{d} 行情表無證券資料")
    return d, records


def backfill_market(cache, dates, days):
    otc = "https://www.tpex.org.tw/www/zh-tw"
    jobs = []
    snapshots = cache["holdings"]
    wanted = [d for d in dates if d in snapshots][-days:]
    for d in wanted:
        ymd = f"{d[:4]}/{d[4:6]}/{d[6:]}"
        feeds = {
            "listed_quotes": (f"{TWSE}/afterTrading/MI_INDEX?date={d}&type=ALLBUT0999&response=json",
                lambda x, d=d: dated_table(x, d, ("證券代號", "成交股數", "成交金額", "收盤價"),
                    {"volume": "成交股數", "amount": "成交金額", "close": "收盤價"})),
            "otc_quotes": (f"{otc}/afterTrading/dailyQuotes?date={ymd}&id=&response=json",
                lambda x, d=d: dated_table(x, d, ("代號", "成交金額(元)", "收盤"),
                    {"volume": "成交股數", "amount": "成交金額(元)", "close": "收盤"})),
            "listed_institutions": (f"{TWSE}/fund/T86?date={d}&selectType=ALL&response=json",
                lambda x, d=d: listed_institutions(x, d)),
            "otc_institutions": (f"{otc}/insti/dailyTrade?date={ymd}&type=Daily&sect=AL&response=json",
                lambda x, d=d: dated_table(x, d, ("代號", "三大法人買賣超股數合計"),
                    {"foreign": 10, "trust": 13, "dealer": 22, "total": "三大法人買賣超股數合計"})),
        }
        for key, (url, parse) in feeds.items():
            if d not in cache.get(key, {}):
                jobs.append((d, key, url, parse))
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(d, key, pool.submit(request, url), parse) for d, key, url, parse in jobs]
        for d, key, future, parse in futures:
            try:
                _, records = parse(future.result())
                # Preserve 20-session lookback for current and recently introduced holdings.
                keep = set().union(*(snapshots[p] for p in snapshots if p >= d))
                cache.setdefault(key, {})[d] = {k: v for k, v in records.items() if k in keep}
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                errors.append(f"{d} {LABELS[key]}：{exc}")
    return {"label": LABELS["market_history"], "ok": not errors,
            "date": max((d for d in wanted if all(d in cache.get(k, {}) for k in
                    ("listed_quotes", "otc_quotes", "listed_institutions", "otc_institutions"))), default=None),
            **({"error": "；".join(errors[:8]), "error_count": len(errors)} if errors else {})}


class SettlementTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_report = False
        self.cells = []
        self.rows = []
        self.reading = False
        self.buffer = []

    def handle_starttag(self, tag, attrs):
        if dict(attrs).get("id") == "printhere":
            self.in_report = True
        if self.in_report and tag == "tr":
            self.cells = []
        if self.in_report and tag == "td":
            self.reading = True
            self.buffer = []

    def handle_data(self, text):
        if self.reading:
            self.buffer.append(text)

    def handle_endtag(self, tag):
        if self.in_report and tag == "td":
            self.cells.append("".join(self.buffer).strip())
            self.reading = False
        if self.in_report and tag == "tr" and self.cells:
            self.rows.append(self.cells)
        if self.in_report and tag == "table":
            self.in_report = False


def settlement_history(html):
    parser = SettlementTable()
    parser.feed(html)
    matches = {}
    for cells in parser.rows:
        if len(cells) < 3 or not re.fullmatch(r"\d{4}/\d{2}/\d{2}", cells[0]) or not re.fullmatch(r"\d{6}(?:[WF]\d)?", cells[1]):
            continue
        price = number(cells[2])
        if price and price > 0:
            matches.setdefault(dated(cells[0]), []).append(price)
    if not matches:
        raise ValueError("找不到期交所臺指選擇權歷史結算資料")
    return max(matches), matches


def calendar_month(doc, month):
    if doc.get("stat") != "OK" or not doc.get("data") or dated(doc.get("date"))[:6] != month:
        raise ValueError("交易日曆回傳不完整")
    i = doc["fields"].index("收盤指數")
    prices = {dated(row[0]): required_number(row[i]) for row in doc["data"]}
    if any(d[:6] != month or p <= 0 for d, p in prices.items()):
        raise ValueError("交易日曆日期或收盤指數異常")
    return prices


def differences(current, previous, units, previous_units):
    for code in sorted(current.keys() | (previous or {}).keys()):
        now = current.get(code)
        before = (previous or {}).get(code)
        current_shares = now["shares"] if now else 0
        old_shares = before["shares"] if before else 0
        shares_delta = current_shares - old_shares if previous is not None else None
        allocation_delta = current_shares/units-old_shares/previous_units if previous is not None and units and previous_units else None
        flow_shares = old_shares*(units/previous_units-1) if shares_delta is not None and units and previous_units else None
        yield {**(now or before), "weight": now["weight"] if now else None, "shares": current_shares,
               "shares_delta": shares_delta, "flow_shares": flow_shares,
               "rebalance_shares": change(shares_delta, flow_shares), "shares_per_unit_delta": allocation_delta}


def stock_market(dates, snapshots, cache):
    quotes_by_day = {}
    institution_by_day = {}
    for name in ("listed_quotes", "otc_quotes", "listed_institutions", "otc_institutions"):
        target = quotes_by_day if name.endswith("quotes") else institution_by_day
        for d, records in cache.get(name, {}).items():
            market = target.setdefault(d, {})
            for code, row in records.items():
                market[code] = row if code not in market else None
    result = {}
    for i, d in enumerate(dates):
        if d not in snapshots:
            continue
        records = {}
        for code in snapshots[d]:
            quote = quotes_by_day.get(d, {}).get(code) or {}
            inst = institution_by_day.get(d, {}).get(code) or {}
            past = [(quotes_by_day.get(p, {}).get(code) or {}).get("volume") for p in dates[max(0, i-20):i]]
            present = [x for x in past if x is not None]
            volume = quote.get("volume")
            ratio = volume/mean(present) if volume is not None and len(present) == 20 and mean(present) > 0 else None
            records[code] = {**quote, **inst, "volume_ratio": ratio, "volume_samples": len(present)}
        matched = [r for r in records.values() if r.get("total") is not None and (r.get("close") or 0) > 0 and (r.get("amount") or 0) > 0]
        complete = len(matched) == len(records) and bool(records)
        result[d] = {"rows": records, "matched": len(matched), "count": len(records),
                     "proxy": sum(r["total"]*r["close"] for r in matched)/sum(r["amount"] for r in matched) if complete else None,
                     "breadth": mean((r["total"] > 0)-(r["total"] < 0) for r in matched) if complete else None}
    return result


def write_csv(path, rows):
    output = io.StringIO(newline="")
    fields = list(dict.fromkeys(k for row in rows for k in row))
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v)
                         for k, v in row.items()})
    with NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(output.getvalue())
            f.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def update(backfill_days=2):
    now = datetime.now(ZoneInfo("Asia/Taipei"))
    cache_file = ROOT/"v3-cache.json"
    cache = load(cache_file, {})
    status = {}
    snapshots = cache.setdefault("holdings", {})
    funds = cache.setdefault("funds", {})
    prices = cache.setdefault("prices", {})
    expiry = cache.setdefault("expiry", {})

    def record(key, url, parser, store, getter=request):
        result = {"label": LABELS[key], "source": url}
        try:
            newest = store(*parser(getter(url)))
            result.update(ok=True, date=newest)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            result.update(ok=False, error=str(exc))
        status[key] = result

    def save_fund(d, stocks, units):
        if snapshots and d < max(snapshots):
            raise ValueError(f"基金持股來源回傳舊資料日 {d}")
        snapshots[d] = stocks
        for date_, unit in units.items():
            funds.setdefault(date_, {}).update(unit)
        return max(snapshots)

    def store_day(key, d, records):
        series = cache.setdefault(key, {})
        if series and d < max(series):
            raise ValueError(f"來源回傳舊資料日 {d}")
        previous = series.get(d)
        if isinstance(previous, dict) and isinstance(records, dict):
            records = {**previous, **{
                code: {**previous.get(code, {}), **{key: value for key, value in row.items() if value is not None}}
                for code, row in records.items()
            }}
        series[d] = records
        return d

    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = {key: pool.submit(request, url) for key, url in SOURCES.items()}
        record("fund", UJU, fund_snapshot, save_fund, lambda _: pending["fund"].result())
        for key, parser in {
            "listed_quotes": lambda r: quotes(r, False),
            "otc_quotes": lambda r: quotes(r, True),
            "otc_institutions": otc_institutions,
            "futures_institutions": lambda r: exchange_rows([v for v in r if v["ContractCode"] == "臺股期貨"], "Date"),
            "settlements": lambda r: exchange_rows([v for v in r if v["Contract"] == "TXO"], "TheFinalSettlementDay"),
        }.items():
            record(key, SOURCES[key], parser, lambda d, r: store_day(key, d, r), lambda _: pending[key].result())
    history_status = {"label": LABELS["holdings_history"], "source": "https://etf.ujusoft.com/api/events",
                      "date": max(snapshots, default=None)}
    status["holdings_history"] = history_status
    try:
        if not status["fund"]["ok"]:
            raise ValueError("當次完整持股讀取失敗")
        doc = pending["fund"].result()
        latest_fund = dated(doc["summary"]["as_of_date"])
        first = min(dated(r["trade_date"]) for r in doc["series"])
        if first not in snapshots:
            restored, error = historical_holdings(latest_fund, snapshots[latest_fund], doc, request)
            for d, records in restored.items():
                snapshots.setdefault(d, records)
            if error:
                raise ValueError(error)
        history_status.update(ok=True, count=len(snapshots), first_date=min(snapshots))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        history_status.update(ok=False, error=str(exc))

    for d, rows in cache.get("settlements", {}).items():
        if any(number(r["TheFinalSettlementPrice"]) is not None for r in rows):
            expiry[d] = "期交所"

    quote_dates = cache.get("listed_quotes", {})
    if quote_dates:
        d = max(quote_dates)
        url = f"{TWSE}/fund/T86?date={d}&selectType=ALL&response=json"
        record("listed_institutions", url, lambda x: listed_institutions(x, d),
               lambda d, r: store_day("listed_institutions", d, r))

    official_prices = cache.setdefault("official_settlement_prices", {})

    def save_settlement_history(d, matches):
        official_prices.update(matches)
        return max(official_prices)

    record("official_history", SETTLEMENTS, settlement_history, save_settlement_history, lambda u: request(u, html=True))
    for d in official_prices:
        expiry[d] = "期交所"
    if official_prices:
        status["official_history"]["date"] = max(official_prices)

    history = load(ROOT/"00406A-history16.json", {})
    derivatives = load(ROOT/"00406A-v16.json", {})
    exposure = {dated(r["trade_date"]): r for r in history.get("exposure", [])}
    for row in derivatives.get("series", []):
        nav = number(row.get("nav_ntd"))
        if nav and nav > 0:
            funds.setdefault(dated(row["trade_date"]), {})["nav"] = nav
    for row in history.get("settlements", []):
        expiry.setdefault(dated(row["expiry_date"]), "宇津")
    for d, r in exposure.items():
        if r.get("settle_day") is True:
            expiry.setdefault(d, "宇津")
    current = derivatives.get("current_options", [])
    if current:
        d = dated(derivatives["date"])
        puts = [number(r["contracts"]) for r in current if "賣權" in r.get("contract_name", "")]
        if all(x is not None for x in puts) and all(re.search("買權|賣權", r.get("contract_name", "")) for r in current):
            cache.setdefault("sp", {})[d] = sum(-x for x in puts if x < 0)
    for d, sp in cache.get("sp", {}).items():
        exposure.setdefault(d, {})["sp_lots"] = sp

    month_start = date.fromisoformat(min(exposure, default=now.strftime("%Y%m%d"))).replace(day=1)
    months = []
    cursor = now.date().replace(day=1)
    while cursor >= month_start:
        months.append(cursor.strftime("%Y%m"))
        cursor = (cursor-timedelta(days=1)).replace(day=1)
    calendar_errors = []
    for m in reversed(months):
        if m != months[0] and any(d.startswith(m) for d in prices):
            continue
        url = f"{TWSE}/TAIEX/MI_5MINS_HIST?date={m}01&response=json"
        try:
            prices.update(calendar_month(request(url), m))
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            calendar_errors.append(f"{m}：{exc}")
    status["calendar"] = {"label": LABELS["calendar"], "source": f"{TWSE}/TAIEX/MI_5MINS_HIST",
                          "date": max(prices, default=None), "ok": not calendar_errors}
    if calendar_errors:
        status["calendar"]["error"] = "；".join(calendar_errors)

    # Use only a contiguous suffix of verified calendar months for forward returns.
    known = {d[:6] for d in prices}
    contiguous = []
    for m in months:
        if m not in known:
            if not contiguous:
                continue
            break
        contiguous.append(m)
    first_study_day = min(exposure, default=min(snapshots, default="00000000"))
    prices_for_study = {d: p for d, p in prices.items() if d[:6] in contiguous and d >= first_study_day}
    dates = sorted(prices_for_study)
    if dates and snapshots and backfill_days > 0:
        status["market_history"] = backfill_market(cache, dates, backfill_days)
    rows_by_day = {}
    for i, d in enumerate(dates):
        if d not in snapshots:
            continue
        previous = dates[i-1] if i else None
        rows_by_day[d] = list(differences(snapshots[d], snapshots.get(previous), funds.get(d, {}).get("units"),
                                          funds.get(previous, {}).get("units")))

    # Retain component quotes and short full-market snapshots for new entries.
    keep_quotes = set(dates[-21:])
    held_codes = set().union(*snapshots.values()) if snapshots else set()
    for key in ("listed_quotes", "otc_quotes", "listed_institutions", "otc_institutions"):
        for d, feed in cache.get(key, {}).items():
            if d in keep_quotes and key.endswith("quotes"):
                continue
            codes = held_codes if key.endswith("quotes") else snapshots.get(d, {})
            cache[key][d] = {code: row for code, row in feed.items() if code in codes}
    market = stock_market(dates, snapshots, cache)
    # Keep previously computed volume ratios after their lookback quotes are pruned.
    saved_market = cache.setdefault("volume_ratios", {})
    for d, record in market.items():
        prior = saved_market.setdefault(d, {})
        for code, row in record["rows"].items():
            if row["volume_ratio"] is not None:
                prior[code] = row["volume_ratio"]
            elif code in prior:
                row.update(volume_ratio=prior[code], volume_samples=20)
        for row in rows_by_day.get(d, []):
            row.update(record["rows"].get(row["code"], {}))

    movements = {}
    for event in derivatives.get("events", []):
        if event.get("asset_type") != "OPTION" or number(event.get("contracts_delta")) in (None, 0):
            continue
        before, after = number(event.get("contracts_before")), number(event.get("contracts_after"))
        if before is not None and after is not None and event.get("expiry_date"):
            movements.setdefault(dated(event["trade_date"]), []).append((event["expiry_date"], abs(before), abs(after)))
    rolls = {}
    for d, rows in movements.items():
        increased = {expiry for expiry, before, after in rows if after > before}
        decreased = {expiry for expiry, before, after in rows if after < before}
        if any(a != b for a in increased for b in decreased):
            rolls[d] = True

    # Current OpenAPI also covers a newly published date before the report page updates.
    settlement_prices = {**official_prices}
    for d, records in cache.get("settlements", {}).items():
        settlement_prices[d] = sorted({number(r["TheFinalSettlementPrice"]) for r in records
                                        if number(r["TheFinalSettlementPrice"]) is not None})
    research = study(prices_for_study, exposure, expiry, market, funds, rolls, rows_by_day, settlement_prices)
    latest = max(snapshots, default=None)
    stocks = rows_by_day.get(latest, list(snapshots.get(latest, {}).values()))
    for r in funds.values():
        r.pop("unit_delta", None)
    for i, d in enumerate(dates[1:], 1):
        previous_units = funds.get(dates[i-1], {}).get("units")
        if d in funds and "units" in funds[d] and previous_units is not None:
            funds[d]["unit_delta"] = funds[d]["units"]-previous_units
    fund_rows = [{"date": d, **r} for d, r in sorted(funds.items())]
    for key, dates_by_source in {**cache, "fund": snapshots}.items():
        if key in status and dates_by_source and not status[key].get("date"):
            status[key]["date"] = max(dates_by_source)
    fut = cache.get("futures_institutions", {})
    fut_day = max(fut, default=None)
    total_data = {"date": latest, "stocks": stocks, "funds": fund_rows, "status": status, "attempt": now.isoformat(),
                  "coverage": {d: [r["matched"], r["count"]] for d, r in market.items()},
                  "futures_date": fut_day, "futures_institutions": fut.get(fut_day, []), **research}
    write(cache_file, cache)
    write(ROOT/"v3.json", total_data)
    write_csv(ROOT/"v3-holdings.csv", [{"date": d, **row} for d, rows in sorted(rows_by_day.items()) for row in rows])
    write_csv(ROOT/"v3-fund.csv", fund_rows)
    write_csv(ROOT/"v3-research.csv", research["backtests"])
    write_csv(ROOT/"v3-daily.csv", [{**r, "returns": json.dumps(r["returns"])} for r in research["days"]])
    for record_ in status.values():
        if not record_["ok"]:
            print(f"::warning::{record_['label']}：{record_['error']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill-days", type=int, default=2)
    args = parser.parse_args()
    if args.backfill_days < 0:
        parser.error("--backfill-days must be nonnegative")
    update(args.backfill_days)
