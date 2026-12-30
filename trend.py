"""Сильные тренды на многих рынках: откат к средней при сильном дневном тренде."""
import math

HOUR = 3_600_000
DAY = 24 * HOUR
LEVERAGE = 20         # если у рынка в Walt максимум ниже, берём его максимум
RISK = 0.10           # стоп, доля маржи
REWARD = 0.32         # тейк, доля маржи
MAX_HOURS = 72
MIN_ADX = 0.25
MIN_STRENGTH = 1.5
FEES = 0.0018         # комиссия за вход и выход вместе

CRYPTO = """BTC ETH SOL XRP DOGE BNB ADA AVAX LINK DOT NEAR UNI APT SEI CRV LDO HBAR ZEC
SUI TAO WLD JUP AAVE ONDO TRX ARB OP BCH INJ XLM FIL ENA PENGU PUMP PEPE BONK WIF TRUMP
VIRTUAL PYTH ALGO DYDX POL ASTER XPL WLFI""".split()
STOCKS = """NVDA TSLA AAPL AMZN GOOGL META MSTR MU ORCL CRWV TSM MRVL GME BABA COIN HOOD
PLTR INTC AMD AVGO IREN SNDK LITE AAOI RKLB DELL IBM NOW BE MRNA NFLX NET TTWO""".split()

# Максимальное плечо в Walt там, где оно ниже 20x (на 25.12.2026).
LIMITS = {
    15: "DOGE NEAR UNI ARB OP",
    10: """ADA AVAX LINK DOT APT SEI CRV LDO SUI WLD JUP AAVE ONDO TRX BCH ENA PUMP PEPE BONK
        WIF TRUMP XPL MSTR ORCL CRWV TSM MRVL GME BABA COIN HOOD PLTR INTC AMD AVGO IREN LITE
        AAOI RKLB DELL IBM NOW BE MRNA NFLX NET TTWO""",
    8: "PENGU POL",
    5: "HBAR TAO INJ XLM FIL VIRTUAL PYTH ALGO DYDX ASTER WLFI",
}
CAPS = {ticker: cap for cap, names in LIMITS.items() for ticker in names.split()}


def smooth(values, alpha):
    out = [values[0]]
    for v in values[1:]:
        out.append(v * alpha + out[-1] * (1 - alpha))
    return out


def daily_from(hours):
    days = {}
    for t, _, h, l, c in hours:
        d = days.setdefault(t // DAY, [h, l, c])
        d[0], d[1], d[2] = max(d[0], h), min(d[1], l), c
    return [(d, *days[d]) for d in sorted(days)]


def daily_trend(days):
    """Завершённые дни (день, high, low, close) -> (сторона, ADX, сила, дневной ход)."""
    if len(days) < 60:
        return None
    c = [d[3] for d in days]
    tr, up, down = [], [], []
    for (_, ph, pl, pc), (_, h, l, _) in zip(days, days[1:]):
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        u, w = h - ph, pl - l
        up.append(u if u > w and u > 0 else 0.0)
        down.append(w if w > u and w > 0 else 0.0)
    atr, pu, pd = (smooth(x, 1 / 14) for x in (tr, up, down))
    adx = smooth([abs(a - b) / (a + b) if a + b else 0.0 for a, b in zip(pu, pd)], 1 / 14)
    moves = [math.log(b / a) for a, b in zip(c[-31:], c[-30:])]
    mean = sum(moves) / 30
    dev = math.sqrt(sum((m - mean) ** 2 for m in moves) / 29)
    strength = sum(moves) / (dev * math.sqrt(30)) if dev else 0.0
    e20, e50 = smooth(c, 2 / 21)[-1], smooth(c, 2 / 51)[-1]
    side = "long" if c[-1] > e20 > e50 else "short" if c[-1] < e20 < e50 else None
    return side, adx[-1], strength, atr[-1] / c[-1]


def find(hours, days, now):
    """hours: закрытые часовые свечи. Сигнал на последней из них или None."""
    today = hours[-1][0] // DAY
    day = daily_trend([d for d in days if d[0] < today])
    if not day or len(hours) < 300:
        return None
    side, adx, strength, move = day
    if (not side or adx <= MIN_ADX or abs(strength) <= MIN_STRENGTH
            or (strength > 0) != (side == "long")):
        return None
    closes = [h[4] for h in hours]
    level = smooth(closes[:-1], 2 / 81)[-1]
    _, _, high, low, close = hours[-1]
    if side == "long":
        hit = closes[-2] > level and low <= level and close >= level * 0.997
    else:
        hit = closes[-2] < level and high >= level and close <= level * 1.003
    if not hit:
        return None
    return {"side": side, "move": move, "strength": abs(strength), "close": close}


def open_signal(ticker, side, price, now):
    d, lev = (1 if side == "long" else -1), min(LEVERAGE, CAPS.get(ticker, LEVERAGE))
    return {"side": side, "price": price, "time": now, "leverage": lev, "next": now,
            "stop": price * (1 - d * RISK / lev), "take": price * (1 + d * REWARD / lev)}


def exit_of(sig, candles, size, price, now, max_hours):
    """Чем закончился сигнал: (что случилось, цена выхода) или None."""
    d = 1 if sig["side"] == "long" else -1
    result, out = None, price
    for t, o, high, low, _ in candles:
        if t < sig["next"]:
            continue
        if (low <= sig["stop"]) if d == 1 else (high >= sig["stop"]):
            result = "stop"
            out = min(o, sig["stop"]) if d == 1 else max(o, sig["stop"])
        elif (high >= sig["take"]) if d == 1 else (low <= sig["take"]):
            result, out = "take", sig["take"]
        if result:
            break
        if t + size <= now:
            sig["next"] = t + size
    if not result and now - sig["time"] >= max_hours * HOUR:
        result = "time"
    return (result, out) if result else None


def check_open(sig, candles, size, price, now):
    """Итог открытого сигнала: (что случилось, результат в долях маржи) или None."""
    done = exit_of(sig, candles, size, price, now, MAX_HOURS)
    if not done:
        return None
    d = 1 if sig["side"] == "long" else -1
    return done[0], (d * (done[1] / sig["price"] - 1) - FEES) * sig["leverage"]
