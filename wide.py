"""Тот же вход по сильному тренду, но широкий стоп, тейк в 1,5 раза дальше и малый размер."""
import os

import trend

STOP = 1.5              # стоп в средних дневных ходах цены
REWARD = 1.5            # тейк дальше стопа во столько раз
MAX_HOURS = 240
SLOTS = 2               # открыто не больше
RISK = 0.02             # доля счёта, которую теряем на стопе
LEVERAGE = 5
MAX_LOSS = 0.4          # на стопе уходит не больше этой доли маржи, до ликвидации далеко
FUNDING = 0.000012      # фандинг за час, с запасом считаем его расходом


def open_signal(ticker, side, move, price, now):
    d = 1 if side == "long" else -1
    share = min(max(STOP * move, 0.005), 0.2)
    cap = trend.CAPS.get(ticker, LEVERAGE)
    return {"side": side, "price": price, "time": now, "next": now, "share": share,
            "leverage": max(1, min(LEVERAGE, cap, int(MAX_LOSS / share))),
            "stop": price * (1 - d * share), "take": price * (1 + d * share * REWARD)}


def check_open(sig, candles, size, price, now):
    """Итог сигнала: (что случилось, результат в рисках) или None."""
    done = trend.exit_of(sig, candles, size, price, now, MAX_HOURS)
    if not done:
        return None
    d = 1 if sig["side"] == "long" else -1
    cost = trend.FEES + FUNDING * (now - sig["time"]) / trend.HOUR
    return done[0], (d * (done[1] / sig["price"] - 1) - cost) / sig["share"]


def risk_usd():
    """Сумма риска из секрета RISK_USD. В журнал её не печатать: репозиторий открытый."""
    try:
        value = float(os.environ.get("RISK_USD", "").strip().replace(",", "."))
    except ValueError:
        return None
    return value if 0 < value < 1e6 else None


def margin(sig):
    """Маржа на единицу риска: при потере на стопе в 1 $ нужна такая маржа в $."""
    return 1 / (sig["share"] * sig["leverage"])
