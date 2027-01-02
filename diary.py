"""Сводки по дневнику сделок. Итоги дней присылает мини-апка из docs/index.html."""
import json
from datetime import date, timedelta

UNIT = 10_000       # апка считает деньги целыми, 1 $ = 10000
KEEP = 60           # столько последних дней помним
SUNDAY = 21         # час, после которого приходит итог недели


def receive(book, updates, chat):
    """Складывает итоги дней из апки: {дата: [чистыми, комиссия, сделок, прибыльных]}."""
    for u in updates:
        book["offset"] = u["update_id"] + 1
        message = u.get("message", {})
        if str(message.get("chat", {}).get("id")) != chat or "web_app_data" not in message:
            continue
        try:
            days = json.loads(message["web_app_data"]["data"])["days"]
            clean = {date.fromisoformat(d).isoformat(): [int(x) for x in row]
                     for d, row in days.items()}
            if any(len(row) != 4 for row in clean.values()):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            print("Непонятные данные из дневника, пропускаю")
            continue
        book["days"].update(clean)
    for old in sorted(book["days"])[:-KEEP]:
        del book["days"][old]


def reports(book, now):
    """Сводки, которым пришло время. Каждая уходит один раз."""
    out, today = [], now.date()
    # При первом запуске прошлые дни не отчитываем.
    book.setdefault("day_sent", (today - timedelta(1)).isoformat())
    book.setdefault("week_sent", "")
    yesterday = today - timedelta(1)
    if book["day_sent"] < yesterday.isoformat():
        out.append(text(f"Итог дня, {yesterday:%d.%m}", book, [yesterday]))
        book["day_sent"] = yesterday.isoformat()
    if today.weekday() == 6 and now.hour >= SUNDAY and book["week_sent"] != today.isoformat():
        start = today - timedelta(6)
        out.append(text(f"Итог недели, {start:%d.%m}–{today:%d.%m}", book,
                        [start + timedelta(i) for i in range(7)]))
        book["week_sent"] = today.isoformat()
    return out


def text(title, book, days):
    rows = [book["days"].get(d.isoformat(), [0, 0, 0, 0]) for d in days]
    net, fee, count, wins = map(sum, zip(*rows))
    if not count:
        return f"📒 {title}: сделок в дневнике нет"
    return (f"📒 {title}: {cash(net)}\n"
            f"Сделок {count}, в плюс {wins}. До комиссии {cash(net + fee)}, комиссия {cash(fee, '')}")


def cash(units, plus="+"):
    cents = round(abs(units) / UNIT * 100)
    sign = "" if not cents else plus if units > 0 else "−"
    return f"{sign}{cents // 100},{cents % 100:02d} $"
