"""Public news discovery. A published report is not verified impact geometry."""

import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from itertools import zip_longest
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from news_estimates import estimate_news_locations

WIB = timezone(timedelta(hours=7))
MONTHS = dict(zip(
    "jan feb mar apr mei jun jul agu sep okt nov des".split(), range(1, 13)))
HAZARDS = (
    ("unrest", r"kerusuhan|kericuhan|bentrokan|\bbentrok\b|\brusuh\b|\bricuh\b|pemalangan|blokade|huru.hara|\briots?\b|\bunrest\b"),
    ("flood", r"banjir|tanggul"),
    ("volcano", r"erupsi|gunung api|vulkan|lahar"),
    ("earthquake", r"gempa|tsunami"),
    ("wildfire", r"karhutla|kebakaran"),
    ("weather", r"cuaca ekstrem|angin kencang|kekeringan"),
    ("other", r"longsor|jembatan|akses jalan"),
)


class NewsResults(list):
    def __init__(self, records=(), warnings=()):
        super().__init__(records)
        self.warnings = list(warnings)


class BulletinHTML(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.text = []
        self.headline = []
        self._anchor = None
        self._skip = 0
        self._h1 = False
        self.paragraphs = []
        self._paragraph = None
        self._article_depth = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "a":
            self._anchor = [attrs.get("href", ""), []]
        if tag == "h1":
            self._h1 = True
        if tag == "article":
            self._article_depth += 1
        if tag == "p" and (self._article_depth or "justify" in attrs.get("style", "")):
            self._paragraph = []

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag == "a" and self._anchor is not None:
            href, words = self._anchor
            self.links.append((href, " ".join(" ".join(words).split())))
            self._anchor = None
        if tag == "h1":
            self._h1 = False
        if tag == "article":
            self._article_depth = max(0, self._article_depth - 1)
        if tag == "p" and self._paragraph is not None:
            text = " ".join(" ".join(self._paragraph).split())
            if text:
                self.paragraphs.append(text)
            self._paragraph = None

    def handle_data(self, data):
        if self._skip:
            return
        self.text.append(data)
        if self._anchor is not None:
            self._anchor[1].append(data)
        if self._h1:
            self.headline.append(data)
        if self._paragraph is not None:
            self._paragraph.append(data)


def bulletin_url(href, base):
    """Only follow BNPB article links; strip query/fragment duplicate variants."""
    parsed = urlsplit(urljoin(base, href))
    if parsed.scheme not in ("http", "https") or parsed.hostname not in (
            "bnpb.go.id", "www.bnpb.go.id"):
        return None
    path = re.sub(r"/+", "/", parsed.path).rstrip("/")
    if not re.match(r"^/(?:index.php/)?berita/[^/]+$", path):
        return None
    return urlunsplit(("https", "www.bnpb.go.id", path.replace("/index.php/", "/"), "", ""))


def publication_time(text):
    # BNPB's visible timestamp, e.g. "05 Nov 2026 11:11 WIB".
    match = re.search(
        r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\s+(\d{2}):(\d{2})\s+WIB\b",
        text)
    if not match:
        return None
    day, month, year, hour, minute = match.groups()
    month = MONTHS.get(month.lower()[:3])
    if month is None:
        return None
    try:
        return datetime(int(year), month, int(day), int(hour), int(minute), tzinfo=WIB)
    except ValueError:
        return None


def fetch_bnpb_bulletins(http, settings, now=None):
    deadline = time.monotonic() + float(settings.get("fetch_budget_seconds", 30))
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=float(settings.get("lookback_hours", 72)))
    base = settings["url"]
    index = BulletinHTML(http.get(base))
    candidates = {}
    for href, title in index.links:
        url = bulletin_url(href, base)
        relevant = any(re.search(pattern, title, re.I) for _, pattern in HAZARDS)
        relevant = relevant or "perkembangan situasi dan penanganan bencana" in title.lower()
        if url and title and relevant:
            candidates.setdefault(url, title)
    if not candidates:
        raise ValueError("BNPB index has no recognizable bulletin links; check its HTML layout")

    records, failures, dated = [], [], 0
    for url, title in list(candidates.items())[:int(settings.get("max_articles", 8))]:
        if time.monotonic() >= deadline:
            failures.append("BNPB news request budget reached; remaining articles deferred")
            break
        try:
            article = BulletinHTML(http.get(url))
            published = publication_time(" ".join(article.text))
            if published is None:
                raise ValueError("publication timestamp missing")
            dated += 1
            if not cutoff <= published <= now:
                continue
            title = " ".join(" ".join(article.headline).split()) or title
            hazard = next((hazard for hazard, pattern in HAZARDS
                           if re.search(pattern, title, re.I)), "other")
            records.append(dict(
                id="bnpb-news:" + hashlib.sha256(url.encode()).hexdigest()[:20],
                name=title[:240], hazard=hazard, status="unverified",
                lat=None, lng=None, started=None,
                published_at=published.isoformat(), updated=published.isoformat(),
                source="BNPB bulletin", source_url=url, attribution="BNPB",
                news_estimate=estimate_news_locations(title, article.paragraphs),
                notes=["Official BNPB bulletin. Publication time is not the incident start time.",
                       "Location and operational impact require review. No impact zone or SLA change is inferred from this report."],
            ))
        except Exception as exc:
            failures.append(f"{url}: {exc}")
    # Report partial failures too; a changed layout must never look like a healthy empty feed.
    if failures and not dated:
        raise RuntimeError("BNPB bulletin retrieval incomplete: " + "; ".join(failures)[:500])
    if not dated:
        raise ValueError("BNPB bulletins have no usable publication timestamps")
    return NewsResults(records, failures)


UNREST = re.compile(HAZARDS[0][1], re.I)
DETIK_HOSTS = ("www.detik.com", "news.detik.com")


def unrest_article_url(href, base="https://www.detik.com/"):
    """Fixed publisher allowlist; exclude overseas, video and sports sections."""
    try:
        parsed = urlsplit(urljoin(base, href))
        port = parsed.port
    except ValueError:
        return None
    if (parsed.scheme not in ("http", "https") or parsed.hostname not in DETIK_HOSTS
            or parsed.username or parsed.password or port not in (None, 80, 443)):
        return None
    path = parsed.path.rstrip("/")
    if re.search(r"/(?:internasional|international|sepakbola|sport|olahraga|foto-news|video)(?:/|$)", path):
        return None
    path = re.sub(r"/(?:amp|[0-9]+)$", "", path)
    if not re.fullmatch(r"/(?:[a-z0-9-]+/){1,3}d-[0-9]+/[a-z0-9-]+", path):
        return None
    return urlunsplit(("https", parsed.hostname, path, "", ""))


class PublisherHTML(BulletinHTML):
    def __init__(self, html):
        self.meta = {}
        super().__init__(html)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("name") or attrs.get("property") or "").lower()
            self.meta.setdefault(key, attrs.get("content", ""))


def publisher_time(article):
    """Use original publisher publication metadata, never crawl/modified time."""
    epoch = article.meta.get("dtk:publishdateunix")
    if epoch:
        try:
            return datetime.fromtimestamp(int(epoch) / 1000, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    try:
        return datetime.strptime(article.meta.get("publishdate", ""),
                                 "%Y/%m/%d %H:%M:%S").replace(tzinfo=WIB)
    except ValueError:
        return None


def unrest_location_estimate(title):
    # Headlines only: article bodies often discuss Kendari as background to a
    # Papua incident. Funeral destinations and victims' home towns aren't its
    # footprint. Broad province mentions remain context markers only.
    excerpt = re.split(r"\b(?:bakal|akan|dimakamkan|pemakaman|dipulangkan)\b",
                       title, maxsplit=1, flags=re.I)[0]
    origin = re.search(r"\b(?:tewas|meninggal)\b.*?\b(?:dalam|akibat|usai)\s+(?=kerusuhan|kericuhan|bentrok)",
                       excerpt, re.I)
    if origin:
        excerpt = excerpt[origin.end():]
    return estimate_news_locations(excerpt)


def fetch_unrest_reports(http, settings, now=None):
    """Scrape small public search pages and publication metadata, not full copy.

    Interleave queries so the local watch isn't crowded out by one headline.
    A broken layout or missing dates is a failure, not healthy empty coverage.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=float(settings.get("lookback_hours", 72)))
    deadline = time.monotonic() + float(settings.get("fetch_budget_seconds", 35))
    groups, failures = [], []
    for query in (settings.get("queries") or ["kerusuhan", "kericuhan", "Kendari bentrok"])[:5]:
        if time.monotonic() >= deadline:
            failures.append("Unrest discovery request budget reached")
            break
        url = "https://www.detik.com/search/searchall?" + urlencode({"query": query, "sortby": "time"})
        try:
            index = BulletinHTML(http.get(url))
            links, recognizable = {}, False
            for href, title in index.links:
                link = unrest_article_url(href)
                if link and title:
                    recognizable = True
                    if UNREST.search(title):
                        links.setdefault(link, title)
            if not recognizable:
                raise ValueError("No recognizable news links; check the publisher layout")
            groups.append(list(links))
        except Exception as exc:
            failures.append(f"Unrest discovery: {str(exc)[:180]}")
    candidates = list(dict.fromkeys(url for row in zip_longest(*groups)
                                    for url in row if url))
    if not candidates:
        if groups:
            return NewsResults([], failures)
        raise RuntimeError("Unrest news discovery unavailable: " + "; ".join(failures)[:400])
    records, dated = [], 0
    maximum = min(24, max(1, int(settings.get("max_articles", 24))))
    for url in candidates[:maximum]:
        if time.monotonic() >= deadline:
            failures.append("Unrest article request budget reached; remaining articles deferred")
            break
        try:
            article = PublisherHTML(http.get(url))
            published = publisher_time(article)
            if not published:
                raise ValueError("Original publication timestamp missing")
            dated += 1
            if not cutoff <= published <= now:
                continue
            title = " ".join(" ".join(article.headline).split()) or article.meta.get("og:title", "")
            if not title or not UNREST.search(title):
                continue
            # Do not turn a fact-check's repeated rumor into an incident report.
            if re.search(r"cek fakta|hoaks|hoax|benarkah", title, re.I) and not re.search(
                    r"\b(?:imbas|akibat|buntut|dipicu)\b.*(?:hoaks|hoax)|(?:hoaks|hoax).*\b(?:picu|memicu)\b", title, re.I):
                continue
            estimate = unrest_location_estimate(title)
            if not estimate.get("points"):
                # Keep unmapped domestic leads, but don't import foreign reports.
                if re.search(r"papua nugini|papua new guinea|amerika|prancis|bangladesh|nepal|pakistan", title, re.I):
                    continue
            article_id = re.search(r"/d-([0-9]+)/", url).group(1)
            records.append(dict(
                id="detik-unrest:" + article_id, name=title[:240], hazard="unrest",
                status="unverified", lat=None, lng=None, started=None,
                published_at=published.isoformat(), updated=published.isoformat(),
                source="Detik unrest news", source_url=url, attribution="detikcom",
                news_estimate=estimate,
                notes=["Publisher-reported unrest lead; operational impact requires review.",
                       "Publication time is not the incident start time. Follow the source for corrections.",
                       "Screening locations use headline place names only; no road closure, facility disruption or SLA change is inferred."],
            ))
        except Exception as exc:
            failures.append(f"Unrest article: {url}: {str(exc)[:160]}")
    if not dated:
        raise RuntimeError("Unrest reports have no usable publication timestamps: " + "; ".join(failures)[:400])
    return NewsResults(sorted(records, key=lambda row: datetime.fromisoformat(row["published_at"]), reverse=True), failures)
