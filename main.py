"""Сигналы в Telegram. Сделок не открывает, доступа к кошельку не имеет."""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import diary
import news
import rules
import trend
import wide

STATE = "state/state.json"
HOUR = 3_600_000
FIVE = 300_000
WINDOW = 35 * 60_000        # за сколько последних минут ищем касание средней
TZ = ZoneInfo("Europe/Prague")
NAMES = {"long": "ЛОНГ", "short": "ШОРТ"}
QUIET_BEFORE = 2 * HOUR     # перед важным событием новых сигналов не даём
QUIET_AFTER = HOUR // 2
DIARY = "https://doomer0014.github.io/btc-signals/"     # мини-апка из папки docs


def fetch(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def binance(interval, start, coin="BTC"):
    rows = fetch(f"https://data-api.binance.vision/api/v3/klines?symbol={coin}USDT"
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


def send(text, silent=True, **extra):
    """Со звуком идут только новые сигналы, остальное молча."""
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not chat:
        sys.exit("Не задан секрет TELEGRAM_CHAT_ID")
    telegram("sendMessage", chat_id=chat, text=text, disable_notification=silent,
             link_preview_options={"is_disabled": True}, **extra)


def money(x):
    return f"{x:,.0f}".replace(",", " ")


def percent(x):
    return f"{x * 100:+.1f} %".replace(".", ",")


def level(x):
    """Цена с пятью значащими цифрами: и 49 335, и 0,049955."""
    if x >= 10_000:
        return money(x)
    digits = 4 - math.floor(math.log10(x))
    return f"{x:.{max(0, digits)}f}".replace(".", ",")


def clock(ms):
    return datetime.fromtimestamp(ms / 1000, TZ).strftime("%d.%m %H:%M")


def score(state):
    n, wins = state["trades"], state["wins"]
    return (f"Счёт: {n} сигналов, в плюс {wins}, "
            f"итог {percent(state['total'])} маржи одной сделки")


def wide_score(book):
    total = f"{book['total']:+.2f}".replace(".", ",")
    return (f"Счёт: {book['trades']} сигналов, в плюс {book['wins']}, "
            f"итог {total} риска (1 риск = потеря на стопе)")


def step(state, now, hours, fives, quiet=False):
    """Быстрые сигналы BTC 20x. Меняет state и возвращает сообщения."""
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
    if side and not quiet and rules.pulled_back(side, level, low, high, price):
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


def market(ticker, now):
    """Закрытые часовые свечи, дневные свечи и текущая цена."""
    if ticker in trend.CRYPTO:
        hours = binance("1h", now - 500 * HOUR, ticker)
        days = [(t // trend.DAY, h, l, c) for t, _, h, l, c
                in binance("1d", now - 300 * trend.DAY, ticker)]
    else:
        url = (f"{news.YAHOO}/v8/finance/chart/{ticker}?interval=1h&range=1y")
        r = json.loads(news.get(url))["chart"]["result"][0]
        q = r["indicators"]["quote"][0]
        rows = zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"])
        hours = [(x[0] * 1000, *x[1:]) for x in rows if None not in x]
        days = trend.daily_from(hours)
    price = hours[-1][4]
    return [h for h in hours if h[0] + HOUR <= now], days, price


def recent_candles(ticker, since):
    """Пятиминутные свечи с момента since, чтобы точно видеть стоп и тейк."""
    if ticker in trend.CRYPTO:
        return binance("5m", since, ticker)
    r = json.loads(news.get(f"{news.YAHOO}/v8/finance/chart/{ticker}?interval=5m&range=5d"))
    r = r["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    rows = zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"])
    return [(x[0] * 1000, *x[1:]) for x in rows if None not in x and x[0] * 1000 >= since]


def stocks_open(now):
    ny = datetime.fromtimestamp(now / 1000, ZoneInfo("America/New_York"))
    return ny.weekday() < 5 and (10, 30) <= (ny.hour, ny.minute) <= (17, 15)


def scan(state, now, quiet):
    """Сильные тренды. Возвращает (сообщения, сколько монет и акций проверено, сбои)."""
    book = state["trend"]
    tickers = trend.CRYPTO + (trend.STOCKS if stocks_open(now) else [])
    with ThreadPoolExecutor(12) as pool:
        data = dict(zip(tickers, pool.map(
            lambda t: news.safe(t, lambda: market(t, now), None), tickers)))
    failed = [t for t in tickers if not data[t] or not data[t][0]]
    out, found, widest = [], [], []
    fresh = {"coins": 0, "stocks": 0}
    for ticker in tickers:
        if ticker in failed:
            continue
        hours, days, price = data[ticker]
        out += news.safe("широкий стоп " + ticker,
                         lambda: scan_wide(state["wide"], ticker, data[ticker], now, widest), [])
        live = now - hours[-1][0] <= 3 * HOUR       # в праздники свечи акций старые
        fresh["coins" if ticker in trend.CRYPTO else "stocks"] += live
        sig = book["open"].get(ticker)
        if sig:
            path = news.safe(ticker, lambda: recent_candles(ticker, sig["next"]), None)
            if path is None:
                failed.append(ticker)
                continue
            done = trend.check_open(sig, path, FIVE, path[-1][4] if path else price, now)
            if done:
                del book["open"][ticker]
                book["trades"] += 1
                book["wins"] += done[1] > 0
                book["total"] += done[1]
                title = {"take": "✅ Тейк", "stop": "❌ Стоп", "time": "⏱ Вышло 3 дня"}[done[0]]
                out.append(f"{title}: {ticker} {NAMES[sig['side']]} от {level(sig['price'])}\n"
                           f"Результат после комиссии {percent(done[1])} маржи\n"
                           f"Тренды. {score(book)}")
            continue
        last = hours[-1][0]
        if last <= book["seen"].get(ticker, 0) or not live:
            continue
        book["seen"][ticker] = last
        hit = trend.find(hours, days, now)
        if hit and abs(price / hit["close"] - 1) < hit["move"] / 4:
            found.append((hit["strength"], ticker, hit, price))
    for _, ticker, hit, price in sorted(found, key=lambda x: -x[0]):
        if quiet:
            break
        sig = book["open"][ticker] = trend.open_signal(ticker, hit["side"], price, now)
        out.append(trend_text(ticker, sig, now))
    for _, ticker, hit, price in sorted(widest, key=lambda x: -x[0]):
        book = state["wide"]
        if quiet or len(book["open"]) >= wide.SLOTS:
            break
        sig = book["open"][ticker] = wide.open_signal(ticker, hit["side"], hit["move"], price, now)
        out.append(wide_text(ticker, sig, hit["move"], now))
    return out, fresh, failed


def scan_wide(book, ticker, data, now, found):
    """Набор с широким стопом: итоги открытых, новые входы складывает в found."""
    hours, days, price = data
    sig = book["open"].get(ticker)
    if sig:
        path = recent_candles(ticker, sig["next"])
        done = wide.check_open(sig, path, FIVE, path[-1][4] if path else price, now)
        if not done:
            return []
        del book["open"][ticker]
        book["trades"] += 1
        book["wins"] += done[1] > 0
        book["total"] += done[1]
        title = {"take": "✅ Тейк", "stop": "❌ Стоп",
                 "time": "⏱ Вышло 10 дней, закрывай по рынку"}[done[0]]
        result = f"{done[1]:+.2f}".replace(".", ",")
        return [f"{title}: {ticker} {NAMES[sig['side']]} от {level(sig['price'])}\n"
                f"Результат после комиссии {result} риска\n"
                f"Широкий стоп. {wide_score(book)}"]
    last = hours[-1][0]
    if last > book["seen"].get(ticker, 0) and now - last <= 3 * HOUR:
        book["seen"][ticker] = last
        hit = trend.find(hours, days, now)
        if hit and abs(price / hit["close"] - 1) < hit["move"] / 4:
            found.append((hit["strength"], ticker, hit, price))
    return []


def wide_text(ticker, sig, move, now):
    lev, usd, room = sig["leverage"], wide.risk_usd(), move / 4
    if usd:
        cash = lambda x: f"{x:.2f}".replace(".", ",") + " $"
        size = f"Маржа: {cash(usd * wide.margin(sig))} при {lev}x"
        lose, win = "−" + cash(usd), "+" + cash(usd * wide.REWARD)
    else:
        size = f"Маржа: {wide.RISK * wide.margin(sig) * 100:.0f} % счёта при {lev}x"
        lose = percent(-wide.RISK) + " счёта"
        win = percent(wide.RISK * wide.REWARD) + " счёта"
    d = 1 if sig["side"] == "long" else -1
    text = (f"{'🟢' if d == 1 else '🔴'} {ticker} {NAMES[sig['side']]}, "
            f"ШИРОКИЙ СТОП, {lev}x\n\n"
            f"{size}\n"
            f"Вход: около {level(sig['price'])}\n"
            f"Стоп: {level(sig['stop'])} ({percent(-d * sig['share'])} цены, {lose})\n"
            f"Тейк: {level(sig['take'])} ({percent(d * sig['share'] * wide.REWARD)} цены, {win})\n"
            f"Держать до 10 дней, раньше руками не закрывать\n\n"
            f"Вход годится, пока цена {level(sig['price'] * (1 - room))}"
            f"–{level(sig['price'] * (1 + room))}.")
    return text + headlines_for(ticker, now)


def trend_text(ticker, sig, now):
    lev = sig["leverage"]
    room = trend.RISK / lev / 5
    most = " (максимум в Walt)" if lev < trend.LEVERAGE else ""
    text = (f"{'🟢' if sig['side'] == 'long' else '🔴'} {ticker} {NAMES[sig['side']]}, "
            f"сильный тренд, {lev}x{most}\n\n"
            f"Вход: около {level(sig['price'])}\n"
            f"Стоп: {level(sig['stop'])} ({percent(-trend.RISK)} маржи)\n"
            f"Тейк: {level(sig['take'])} ({percent(trend.REWARD)} маржи)\n"
            f"Держать до 3 дней\n\n"
            f"Вход годится, пока цена {level(sig['price'] * (1 - room))}"
            f"–{level(sig['price'] * (1 + room))}.")
    return text + headlines_for(ticker, now)


def headlines_for(ticker, now):
    if ticker in trend.CRYPTO:
        items = news.headlines(now)
    else:
        items = news.safe("новости " + ticker, lambda: news.stock_headlines(ticker, now), [])
    items = news.about(ticker, items)
    if items:
        return "\n\nНовости:\n" + "\n".join(f"• {title}\n{link}" for _, title, link in items)
    return ""


def background(state, now):
    """Страх и жадность, VIX, календарь, заголовки: (громкие сообщения, строка, тишина)."""
    seen, loud, lines = state["news"], [], []
    fear = news.safe("страх и жадность", news.fear_greed, None)
    fright = news.safe("VIX", news.vix, None)
    for key, title, got in (("fear", "Страх и жадность (крипта)", fear), ("vix", "VIX (акции)", fright)):
        if not got:
            lines.append(f"{title}: нет данных")
            continue
        value = str(round(got[0], 1)).replace(".", ",")
        lines.append(f"{title}: {value}, {got[1]}")
        if seen.get(key, got[1]) != got[1]:
            loud.append(f"⚠️ {title}: было «{seen[key]}», стало «{got[1]}» ({value})")
        seen[key] = got[1]
    plan = news.safe("календарь", lambda: news.events(now), None)
    quiet = False
    if plan is None:
        lines.append("Календарь событий: нет данных")
    else:
        quiet = any(-QUIET_AFTER <= t - now <= QUIET_BEFORE for t, _ in plan)
        ahead = [(t, name) for t, name in plan if t > now]
        if ahead:
            lines.append(f"Впереди: {clock(ahead[0][0])} {ahead[0][1]} (США)")
        told = [e for e in seen.get("events", []) if e[0] > now - HOUR]
        for t, name in ahead:
            if t - now <= QUIET_BEFORE and [t, name] not in told:
                told.append([t, name])
                loud.append(f"⚠️ Скоро важное событие: {name} (США), {clock(t)}.\n"
                            "До него и полчаса после новых сигналов не даю.")
        seen["events"] = told
    old = set(seen.get("titles", []))
    fresh = [i for i in news.important(news.headlines(now), now) if i[1] not in old][:3]
    seen["titles"] = ([i[1] for i in fresh] + seen.get("titles", []))[:60]
    if fresh:
        lines.append("Важное в новостях:\n" + "\n".join(f"• {t}\n{u}" for _, t, u in fresh))
    return loud, lines, quiet


def with_defaults(state):
    for key, value in {"open": None, "trades": 0, "wins": 0, "total": 0.0, "news": {}}.items():
        state.setdefault(key, value)
    for name in ("trend", "wide"):
        state.setdefault(name, {"open": {}, "seen": {}, "trades": 0, "wins": 0, "total": 0.0})
    state.setdefault("diary", {"offset": 0, "days": {}})
    return state


def load():
    try:
        with open(STATE) as f:
            return with_defaults(json.load(f))
    except FileNotFoundError:
        return with_defaults({})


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


def diary_button():
    """Ставит под полем ввода кнопку дневника. Только из неё апка может передать итоги боту."""
    send("Дневник сделок готов. Открывай его кнопкой «Дневник» под полем ввода, "
         "а записав сделки, нажми в нём «Отправить боту».",
         reply_markup={"keyboard": [[{"text": "Дневник", "web_app": {"url": DIARY}}]],
                       "resize_keyboard": True, "is_persistent": True})


def check_diary(state, now):
    """Забирает итоги из мини-апки, в полночь и в воскресенье вечером присылает сводку."""
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    book = state["diary"]
    updates = telegram("getUpdates", offset=book["offset"], allowed_updates=["message"])
    diary.receive(book, updates, chat)
    for text in diary.reports(book, datetime.fromtimestamp(now / 1000, TZ)):
        send(text)


def no_signal(state, now, checked, failed, quiet):
    text = f"🔍 {clock(now)[6:]} Сигналов нет. Проверил BTC 20x и тренды: "
    text += f"монет {checked['coins']}, "
    text += f"акций {checked['stocks']}." if checked["stocks"] else "биржа акций закрыта."
    if quiet:
        text += "\nПауза из-за важного события."
    if failed:
        text += f"\nНет цен: {', '.join(failed[:5])}" + (" и другие" if len(failed) > 5 else "")
    running = (["BTC 20x"] if state["open"] else []) + sorted(state["trend"]["open"])
    running += [f"{t} (широкий стоп)" for t in sorted(state["wide"]["open"])]
    if running:
        text += f"\nСлежу за открытыми: {', '.join(running)}"
    return text


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "chat-id":
        return show_chat_id()
    if mode == "diary":
        return diary_button()
    now = int(time.time() * 1000)
    state = load()
    if mode == "check":
        try:
            check_diary(state, now)
        except SystemExit as e:     # сигналы важнее сводок
            print("дневник:", e)
        save(state)     # сводки не должны зависеть от того, ответит ли источник цен
    since = now - WINDOW - FIVE
    if state["open"]:
        since = min(since, state["open"]["next"])
    hours, fives = candles(now, since)
    if mode == "test":
        return send("Проверка связи: бот работает.\n"
                    f"BTC сейчас {money(fives[-1][4])}\nBTC 20x. {score(state)}\nТренды. {score(state['trend'])}\n"
                    f"Широкий стоп. {wide_score(state['wide'])}")
    loud, lines, quiet = background(state, now)
    signals = step(state, now, hours, fives, quiet)
    trends, checked, failed = scan(state, now, quiet)
    for text in loud + signals + trends:
        send(text, silent=text[0] not in "🟢🔴")
    if not signals and not trends:
        send("\n".join([no_signal(state, now, checked, failed, quiet), *lines]))
    save(state)         # после отправки: лучше повтор, чем потерянный сигнал
    print("Проверка прошла. Рынков:", checked, "сигналов и итогов:", len(signals + trends))


if __name__ == "__main__":
    main()
