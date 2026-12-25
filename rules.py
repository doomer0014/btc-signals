"""Правила входа. Один и тот же код используют и бот, и проверка на истории."""

EMA_FAST = 20
EMA_SLOW = 50
LEVERAGE = 20
STOP = 0.005        # 0,5 % цены = 10 % маржи при 20x
TAKE = 0.016        # 1,6 % цены = 32 % маржи при 20x
TOUCH = 0.0005     # насколько близко цена должна подойти к средней
TOO_FAR = 0.002    # если цена уже ушла за среднюю дальше, вход пропускаем
MAX_HOURS = 24
VALID = 0.001       # если цена ушла от входа дальше, сигнал устарел
FEES = 0.0018       # комиссия за вход и выход вместе


def ema(values, period):
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def trend(closes):
    """Закрытия закрытых часовых свечей -> (сторона или None, уровень EMA20)."""
    fast, slow = ema(closes, EMA_FAST), ema(closes, EMA_SLOW)
    return side_of(closes[-1], fast[-1], slow[-1], slow[-6]), fast[-1]


def side_of(close, fast, slow, slow_before):
    if close > fast > slow > slow_before:
        return "long"
    if close < fast < slow < slow_before:
        return "short"
    return None


def pulled_back(side, level, low, high, price):
    """Цена коснулась средней (low/high за последние минуты) и не пробила её."""
    if side == "long":
        return low <= level * (1 + TOUCH) and price >= level * (1 - TOO_FAR)
    if side == "short":
        return high >= level * (1 - TOUCH) and price <= level * (1 + TOO_FAR)
    return False


def targets(side, price):
    d = 1 if side == "long" else -1
    return price * (1 - d * STOP), price * (1 + d * TAKE)


def outcome(side, stop, take, low, high):
    """Что задето свечой. Если оба уровня в одной свече, считаем стоп."""
    if (low <= stop) if side == "long" else (high >= stop):
        return "stop"
    if (high >= take) if side == "long" else (low <= take):
        return "take"
    return None
