# free signals: https://194-242-56-10.sslip.io/m/gh
"""Market news from public RSS feeds (free, no API key).

Feeds are fetched with an honest User-Agent and parsed with defusedxml. Only
headline, link, source and publish time are stored - article bodies are not
scraped. Headlines are matched to watchlist symbols by company-name keywords.
News is context for the human; it does not feed the deterministic trade rules.
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx
from defusedxml import ElementTree as ET
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import PROJECT_ROOT
from app.database.models import NewsRecord
from app.database.session import session_scope

log = logging.getLogger(__name__)

FEEDS = {
    "Google News (NSE/Nifty)": "https://news.google.com/rss/search?q=NSE+OR+Nifty+OR+Sensex+when:1d&hl=en-IN&gl=IN&ceid=IN:en",
    "Economic Times Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Moneycontrol Market Reports": "https://www.moneycontrol.com/rss/marketreports.xml",
}
ANNOUNCEMENT_WORDS = re.compile(
    r"\b(results?|Q[1-4]|dividend|buyback|bonus|split|merger|acquisition|order win|stake|board meeting|"
    r"guidance|downgrade|upgrade|SEBI|penalty|block deal|bulk deal|IPO|rating)\b", re.I)


@dataclass
class NewsItem:
    source: str
    title: str
    url: str
    published_at: datetime | None
    symbols: list[str]
    category: str


def load_company_info() -> dict[str, dict]:
    p = PROJECT_ROOT / "data" / "company_info.json"
    return json.loads(p.read_text()).get("companies", {}) if p.exists() else {}


def _keywords(symbol: str, info: dict) -> list[str]:
    name = info.get("name", "")
    base = re.sub(r"\(.*?\)", "", name).replace("Limited", "").strip()
    words = {symbol}
    if base:
        words.add(base)
        first = base.split()[0]
        if len(first) >= 5 and first.lower() not in {"state", "power", "coal", "bharat", "tata", "bajaj", "adani", "hindustan"}:
            words.add(first)
    m = re.search(r"\((.*?)\)", name)
    if m:
        words.add(m.group(1))
    return [w for w in words if len(w) >= 3]


def match_symbols(title: str, universe: list[str], info: dict[str, dict]) -> list[str]:
    out = []
    for sym in universe:
        for kw in _keywords(sym, info.get(sym, {})):
            if re.search(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", title, re.I if kw != sym else 0):
                out.append(sym)
                break
    return out


MAX_AGE = timedelta(days=7)  # some feeds serve years-old items; never present them as news


def parse_rss(xml_text: str, source: str, universe: list[str], info: dict[str, dict],
              now: datetime | None = None) -> list[NewsItem]:
    root = ET.fromstring(xml_text)
    now = now or datetime.now(timezone.utc)
    items = []
    for it in root.iter("item"):
        # Some feeds escape entities twice ("day&amp;#39;s"): unescape until stable.
        title = (it.findtext("title") or "").strip()
        for _ in range(2):
            title = html.unescape(title)
        link = (it.findtext("link") or "").strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        pub = None
        raw = it.findtext("pubDate")
        if raw:
            try:
                pub = parsedate_to_datetime(raw)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pub = None
        if pub is not None and now - pub > MAX_AGE:
            continue
        syms = match_symbols(title, universe, info)
        cat = "announcement" if syms and ANNOUNCEMENT_WORDS.search(title) else ("company" if syms else "market")
        items.append(NewsItem(source, title[:500], link[:1000], pub, syms, cat))
    return items


def fetch_news(universe: list[str], client: httpx.Client | None = None) -> tuple[list[NewsItem], list[str]]:
    info = load_company_info()
    client = client or httpx.Client(timeout=15.0, headers={"User-Agent": "indian-stock-ai-agent/1.0 (personal research; RSS reader)"},
                                    follow_redirects=True)
    items: list[NewsItem] = []
    errors: list[str] = []
    for source, url in FEEDS.items():
        try:
            r = client.get(url)
            r.raise_for_status()
            items += parse_rss(r.text, source, universe, info)
        except Exception as exc:
            errors.append(f"{source}: {type(exc).__name__}")
            log.warning("news feed failed: %s (%s)", source, type(exc).__name__)
    return items, errors


def store_news(items: list[NewsItem]) -> int:
    if not items:
        return 0
    rows = [dict(source=i.source, title=i.title, url=i.url, published_at=i.published_at, symbols=i.symbols,
                 category=i.category, fetched_at=datetime.now(timezone.utc)) for i in items]
    with session_scope() as s:
        res = s.execute(sqlite_insert(NewsRecord.__table__).values(rows).on_conflict_do_nothing(index_elements=["url"]))
        return res.rowcount or 0
