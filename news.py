"""Фон рынка: страх и жадность, VIX, календарь важных событий, заголовки. Без ИИ."""
import functools
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

HOUR = 3_600_000
AGENT = {"User-Agent": "Mozilla/5.0"}
FEEDS = ("https://www.coindesk.com/arc/outboundfeeds/rss/", "https://cointelegraph.com/rss",
         "https://www.cnbc.com/id/100003114/device/rss/rss.html")
YAHOO = "https://query1.finance.yahoo.com"
CALENDAR = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
IMPORTANT = re.compile(
    r"\b(fed|fomc|powell|rate (cut|hike)s?|cpi|inflation|sec|etfs?|hack(ed)?|exploit(ed)?|"
    r"tariffs?|war|ceasefire|ban(s|ned)?|liquidat\w+|crash(es|ed)?|plunge[sd]?|bankrupt\w*|"
    r"halt(s|ed)?|sanctions?|lawsuit|record high|all-time high)\b", re.I)
NAMES = {"BTC": "Bitcoin", "ETH": "Ethereum|Ether", "SOL": "Solana", "DOGE": "Dogecoin",
         "ADA": "Cardano", "AVAX": "Avalanche", "LINK": "Chainlink", "DOT": "Polkadot",
         "NEAR": "NEAR Protocol", "UNI": "Uniswap", "APT": "Aptos", "HBAR": "Hedera",
         "ZEC": "Zcash", "TAO": "Bittensor", "WLD": "Worldcoin", "JUP": "Jupiter",
         "TRX": "Tron", "ARB": "Arbitrum", "OP": "Optimism", "BCH": "Bitcoin Cash",
         "INJ": "Injective", "XLM": "Stellar", "FIL": "Filecoin", "ENA": "Ethena",
         "TSLA": "Tesla", "AAPL": "Apple", "AMZN": "Amazon", "GOOGL": "Google|Alphabet",
         "META": "Meta", "NVDA": "Nvidia", "MSTR": "Strategy|MicroStrategy", "MU": "Micron",
         "ORCL": "Oracle", "CRWV": "CoreWeave", "TSM": "TSMC", "MRVL": "Marvell",
         "GME": "GameStop", "BABA": "Alibaba", "COIN": "Coinbase", "HOOD": "Robinhood",
         "PLTR": "Palantir", "INTC": "Intel", "AVGO": "Broadcom", "SNDK": "Sandisk",
         "LITE": "Lumentum", "RKLB": "Rocket Lab", "DELL": "Dell", "NOW": "ServiceNow",
         "BE": "Bloom Energy", "MRNA": "Moderna", "NFLX": "Netflix", "NET": "Cloudflare",
         "TTWO": "Take-Two"}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=10) as r:
        return r.read()


def safe(name, job, default):
    """Новости не должны ронять бота: при сбое источника идём дальше без него."""
    try:
        return job()
    except Exception as e:  # noqa: BLE001
        print(f"{name}: не ответил ({type(e).__name__})")
        return default


def fear_greed():
    value = int(json.loads(get("https://api.alternative.me/fng/?limit=1"))["data"][0]["value"])
    for top, name in ((24, "сильный страх"), (44, "страх"), (55, "нейтрально"),
                      (75, "жадность"), (100, "сильная жадность")):
        if value <= top:
            return value, name


def vix():
    data = json.loads(get(f"{YAHOO}/v8/finance/chart/%5EVIX?interval=1d&range=5d"))
    value = data["chart"]["result"][0]["meta"]["regularMarketPrice"]
    for top, name in ((15, "спокойно"), (20, "обычно"), (30, "тревожно")):
        if value < top:
            return value, name
    return value, "очень тревожно"


def events(now):
    """Важные события США на ближайшие трое суток: [(время, название)]."""
    out = []
    for e in json.loads(get(CALENDAR)):
        if e.get("impact") == "High" and e.get("country") == "USD":
            t = int(datetime.fromisoformat(e["date"]).timestamp() * 1000)
            if now - HOUR <= t <= now + 72 * HOUR:
                out.append((t, e["title"]))
    return sorted(out)


@functools.lru_cache(maxsize=1)
def headlines(now):
    out = []
    for url in FEEDS:
        for item in safe(url.split("/")[2], lambda u=url: ET.fromstring(get(u)).iter("item"), ()):
            title, when = item.findtext("title"), item.findtext("pubDate")
            if title and when:
                t = int(parsedate_to_datetime(when).timestamp() * 1000)
                if now - t <= 48 * HOUR:
                    out.append((t, title.strip(), (item.findtext("link") or "").strip()))
    return sorted(out, reverse=True)


def stock_headlines(ticker, now):
    query = urllib.parse.quote(ticker)
    data = json.loads(get(f"{YAHOO}/v1/finance/search?q={query}&newsCount=8&quotesCount=0"))
    return [(n["providerPublishTime"] * 1000, n["title"], n["link"]) for n in data["news"]
            if now - n["providerPublishTime"] * 1000 <= 48 * HOUR]


def about(ticker, items):
    """Только заголовки, где рынок прямо назван."""
    word = NAMES.get(ticker)
    pattern = rf"\b{ticker}\b" + (rf"|\b(?i:{word})\b" if word else "")
    return [i for i in items if re.search(pattern, i[1])][:2]


def important(items, now):
    return [i for i in items if now - i[0] <= 3 * HOUR and IMPORTANT.search(i[1])]
