"""Сигналы BTC в Telegram. Сделок не открывает, доступа к кошельку не имеет."""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import rules

STATE = "state/state.json"
HOUR = 3_600_000
FIVE = 300_000
WINDOW = 35 * 60_000        # за сколько последних минут ищем касание средней
TZ = ZoneInfo("Europe/Prague")
NAMES = {"long": "ЛОНГ", "short": "ШОРТ"}


def fetch(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def binance(interval, start):
    rows = fetch("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT"
                 f"&interval={interval}&startTime={start}&limit=1000")
    return [(x[0], *map(float, x[1:5])) for x in rows]


def hyperliquid(interval, start):
    rows = fetch("https://api.hyperliquid.xyz/info", {
        "type": "candleSnapshot",
        "req": {"coin": "BTC", "interval": interval, "startTime": start,
                "endTime": int(time.time() * 1000)}})
    return [(x["t"], *(float(x[k]) for k in "ohlc")) for x in rows]


def candles(now, since):
    """Часовые и пятиминутные свечи (время, open, high, low, close)."""
    error = None
    for source in (binance, hyperliquid):
        try:
            hours, fives = source("1h", now - 400 * HOUR), source("5m", since)
            if len(hours) > 300 and fives and now - fives[-1][0] < 3 * FIVE:
                return hours, fives
            error = f"{source.__name__}: неполные или старые данные"
        except (OSError, ValueError, KeyError) as e:
            error = f"{source.__name__}: {e}"
        print("источник цен не ответил,", error)
    sys.exit("Нет свежих цен, проверка пропущена")


def telegram(method, **params):
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        sys.exit("Не задан секрет TELEGRAM_TOKEN")
    try:
        return fetch(f"https://api.telegram.org/bot{token}/{method}", params)["result"]
    except urllib.error.HTTPError as e:     # адрес с ключом в журнал не печатаем
        sys.exit(f"Telegram отказал: код {e.code}")
    except OSError:
        sys.exit("Telegram не отвечает")


def send(text):
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not chat:
        sys.exit("Не задан секрет TELEGRAM_CHAT_ID")
    telegram("sendMessage", chat_id=chat, text=text)


def money(x):
    return f"{x:,.0f}".replace(",", " ")


def percent(x):
    return f"{x * 100:+.1f} %".replace(".", ",")


def score(state):
    n, wins = state["trades"], state["wins"]
    return (f"Счёт: {n} сигналов, в плюс {wins}, "
            f"итог {percent(state['total'])} маржи одной сделки")


def step(state, now, hours, fives):
    """Один проход. Меняет state и возвращает сообщения."""
    out = []
    price = fives[-1][4]
    sig = state.get("open")
    if sig:
        result, exit_price = None, price
        for t, _, high, low, close in fives:
            if t < sig["next"]:
                continue
            result = rules.outcome(sig["side"], sig["stop"], sig["take"], low, high)
            if result:
                exit_price = sig[result]
                break
            if t + FIVE <= now:
                sig["next"] = t + FIVE
        if not result and now - sig["time"] >= rules.MAX_HOURS * HOUR:
            result = "time"
        if result:
            d = 1 if sig["side"] == "long" else -1
            net = (d * (exit_price / sig["price"] - 1) - rules.FEES) * rules.LEVERAGE
            state["trades"] += 1
            state["wins"] += net > 0
            state["total"] += net
            state["open"] = None
            title = {"take": "✅ Тейк", "stop": "❌ Стоп", "time": "⏱ Вышло время"}[result]
            out.append(f"{title}: BTC {NAMES[sig['side']]} от {money(sig['price'])}\n"
                       f"Результат после комиссии {percent(net)} маржи\n{score(state)}")
        return out

    closed = [h[4] for h in hours if h[0] + HOUR <= now]
    side, level = rules.trend(closed)
    recent = [c for c in fives if c[0] >= now - WINDOW]
    low, high = min(c[3] for c in recent), max(c[2] for c in recent)
    if side and rules.pulled_back(side, level, low, high, price):
        stop, take = rules.targets(side, price)
        # Свеча, в которой пришёл сигнал, началась раньше входа, её не считаем.
        state["open"] = {"side": side, "price": price, "stop": stop, "take": take,
                         "time": now, "next": fives[-1][0] + FIVE}
        lev = rules.LEVERAGE
        out.append(f"{'🟢' if side == 'long' else '🔴'} BTC {NAMES[side]}, "
                   f"сигнал {lev}x\n\n"
                   f"Вход: около {money(price)}\n"
                   f"Стоп: {money(stop)} ({percent(-rules.STOP * lev)} маржи)\n"
                   f"Тейк: {money(take)} ({percent(rules.TAKE * lev)} маржи)\n"
                   f"Держать до {rules.MAX_HOURS} ч\n\n"
                   f"Вход годится, пока цена {money(price * (1 - rules.VALID))}"
                   f"–{money(price * (1 + rules.VALID))}. Дальше сигнал устарел.\n"
                   "На истории эти правила были в минусе.")
    return out


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"open": None, "trades": 0, "wins": 0, "total": 0.0, "day": ""}


def save(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(state, f)


def show_chat_id():
    """Отвечает каждому, кто написал боту за сутки, номером его чата."""
    chats = {u["message"]["chat"]["id"] for u in telegram("getUpdates") if "message" in u}
    for chat in chats:
        telegram("sendMessage", chat_id=chat, text=f"Номер этого чата: {chat}")
    print("Ответов отправлено:", len(chats))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "chat-id":
        return show_chat_id()
    now = int(time.time() * 1000)
    state = load()
    since = now - WINDOW - FIVE
    if state["open"]:
        since = min(since, state["open"]["next"])
    hours, fives = candles(now, since)
    if mode == "test":
        return send("Проверка связи: бот работает.\n"
                    f"BTC сейчас {money(fives[-1][4])}\n{score(state)}")
    messages = step(state, now, hours, fives)
    local = datetime.now(TZ)
    if local.hour >= 9 and state["day"] != str(local.date()):
        state["day"] = str(local.date())
        waiting = "сигнал открыт, слежу за ним" if state["open"] else "жду сигнал"
        messages.append(f"Бот работает, {waiting}.\n{score(state)}")
    for text in messages:
        send(text)
    save(state)         # после отправки: лучше повтор, чем потерянный сигнал
    print("Проверка прошла, сообщений:", len(messages))


if __name__ == "__main__":
    main()
