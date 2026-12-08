"""Date-aligned, descriptive closing-price event study."""
from math import comb, isfinite, sqrt
from statistics import mean, median, stdev

HORIZONS = (1, 3, 5, 10, 20)


def day(value):
    s = str(value or "").replace("-", "").replace("/", "")
    return str(int(s[:3]) + 1911) + s[3:] if len(s) == 7 and s.isdigit() else s


def number(value):
    try:
        x = float(str(value).replace(",", ""))
        return x if isfinite(x) else None
    except (ValueError, TypeError):
        return None


def change(current, previous):
    return None if current is None or previous is None else current - previous


def returns_stats(values):
    return {
        "n": len(values),
        "mean": mean(values) if values else None,
        "median": median(values) if values else None,
        "positive": mean(x > 0 for x in values) * 100 if values else None,
    }


def correlation(pairs):
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    if len(pairs) < 3:
        return {"n": len(pairs), "r": None}
    x, y = zip(*pairs)
    mx, my = mean(x), mean(y)
    dx = [v - mx for v in x]
    dy = [v - my for v in y]
    scale = sqrt(sum(v*v for v in dx) * sum(v*v for v in dy))
    return {"n": len(pairs), "r": sum(a*b for a, b in zip(dx, dy))/scale if scale else None}


def compare_events(rows):
    """Compare proxy magnitude on settlement and control days using Welch's t statistic."""
    groups = [[abs(row["proxy"]) for row in rows if row["settlement"] == flag
               and row["proxy"] is not None]
              for flag in (True, False)]
    event, control = groups
    t = None
    if min(map(len, groups)) >= 5:
        error = sqrt(stdev(event)**2 / len(event) + stdev(control)**2 / len(control))
        if error:
            t = (mean(event) - mean(control)) / error
        # Inference is intentionally omitted because adjacent days are dependent.
    return {"event": returns_stats(event), "control": returns_stats(control), "t": t}


def concentration_test(rows):
    """Compare incidence with fixed margins, treating each day as one observation."""
    counts = []
    for flag in (True, False):
        values = [abs(r["breadth"]) >= .6 for r in rows if r["breadth"] is not None
                  and r["settlement"] == flag]
        counts.append((sum(values), len(values)))
    (a, n), (b, m) = counts
    positives = a + b
    p = None
    if min(n, m) >= 5 and 0 < positives < n+m:
        denominator = comb(n+m, positives)
        observed = comb(n, a)*comb(m, b)
        p = sum(comb(n, i)*comb(m, positives-i) for i in range(max(0, positives-m), min(n, positives)+1)
                if comb(n, i)*comb(m, positives-i) <= observed)/denominator
    return {"event_hits": a, "event_n": n, "control_hits": b, "control_n": m, "p": p}


def study(prices, exposure, expiry_dates, market, funds, rolls, holdings, settlement_prices=None):
    settlement_prices = settlement_prices or {}
    dates = sorted(d for d, p in prices.items() if p is not None and p > 0)
    rows = []
    expiry_positions = {i for i, d in enumerate(dates) if d in expiry_dates}
    before_expiry = {dates[i-1] for i in expiry_positions if i}
    after_expiry = {dates[i+1] for i in expiry_positions if i+1 < len(dates)}
    for i, d in enumerate(dates):
        previous = dates[i-1] if i else None
        sc_delta = change(exposure.get(d, {}).get("sc_lots"), exposure.get(previous, {}).get("sc_lots"))
        units = funds.get(d, {}).get("units")
        unit_delta = change(units, funds.get(previous, {}).get("units"))
        stocks = holdings.get(d, [])
        shifts = [r["shares_per_unit_delta"] for r in stocks if r.get("shares_per_unit_delta") is not None]
        settled = set(settlement_prices.get(d, ()))
        settlement_price = next(iter(settled)) if len(settled) == 1 else None
        rows.append({
            "date": d, "index": prices[d], "market_return": (prices[d]/prices[previous]-1)*100 if previous else None,
            "sc": exposure.get(d, {}).get("sc_lots"), "sp": exposure.get(d, {}).get("sp_lots"),
            "futures": exposure.get(d, {}).get("fut_lots"), "sc_delta": sc_delta,
            "settlement": d in expiry_dates, "settlement_price": settlement_price,
            "settlement_return": (settlement_price/prices[previous]-1)*100 if settlement_price and previous else None,
            "near_settlement": min((abs(i-j) for j in expiry_positions), default=len(dates)) <= 1,
            "proxy": market.get(d, {}).get("proxy"),
            "breadth": market.get(d, {}).get("breadth"),
            "unit_delta": unit_delta,
            "allocation_delta": sum(abs(x) for x in shifts) if shifts else None,
            "roll": rolls.get(d),
            "returns": {k: (prices[dates[i+k]]/prices[d]-1)*100 for k in HORIZONS if i+k < len(dates)},
        })
    groups = {
        "同期基準（有 SC 變動資料）": lambda r: r["sc_delta"] is not None,
        "SC 增加": lambda r: (r["sc_delta"] or 0) > 0,
        "SC 減少": lambda r: (r["sc_delta"] or 0) < 0,
        "到期前一交易日": lambda r: r["date"] in before_expiry,
        "到期日": lambda r: r["settlement"],
        "到期後一交易日": lambda r: r["date"] in after_expiry,
        "對照：非已知到期日": lambda r: not r["settlement"],
        "法人集中淨買": lambda r: r["breadth"] is not None and r["breadth"] >= 0.6,
        "法人集中淨賣": lambda r: r["breadth"] is not None and r["breadth"] <= -0.6,
        "法人對照：有代理且方向分散": lambda r: r["breadth"] is not None and abs(r["breadth"]) < 0.6,
        "基金單位淨增加": lambda r: (r["unit_delta"] or 0) > 0,
        "基金單位淨減少": lambda r: (r["unit_delta"] or 0) < 0,
        "單位數持平且每單位持股異動": lambda r: r["unit_delta"] == 0 and (r["allocation_delta"] or 0) > 0,
        "有跨到期換倉跡象": lambda r: r["roll"] is True,
    }
    results = []
    for label, predicate in groups.items():
        sample = [r for r in rows if predicate(r)]
        for k in HORIZONS:
            results.append({"group": label, "horizon": k, **returns_stats([r["returns"][k] for r in sample if k in r["returns"]])})
    links = {"法人代理與 SC 變動": ("proxy", "sc_delta"), "法人代理與大盤當日漲跌": ("proxy", "market_return"),
             "SC 變動與大盤當日漲跌": ("sc_delta", "market_return")}
    correlations = {label: correlation((r[x], r[y]) for r in rows) for label, (x, y) in links.items()}
    for label, scope in (("已知到期日", True), ("非已知到期日", False)):
        correlations[label + "：集中方向與大盤當日漲跌"] = correlation(
            (r["breadth"], r["market_return"]) for r in rows
            if r["settlement"] == scope)
    correlations["已知到期日：集中方向與官方結算價漲跌"] = correlation(
        (r["breadth"], r["settlement_return"]) for r in rows)
    return {"days": rows, "backtests": results, "settlement_proxy": compare_events(rows),
            "correlations": correlations, "concentration_test": concentration_test(rows)}
