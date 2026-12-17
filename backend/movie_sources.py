"""Player lookup with embed probes; transient Turbo failures remain candidates."""
import asyncio
from collections import OrderedDict
import html
import json
import re
import time
from urllib.parse import urlparse, urljoin

import aiohttp

API_BASE = "https://fbphdplay.top"
TURBO_API_BASE = "https://fbcdnplayer.com"
TURBO_LOOKUPS = (
    f"{TURBO_API_BASE}/api/players",
    "https://fbdomen.cfd/kinobox/api/players",
)
COLLAPS_HOST = "api.ortified.ws"
COLLAPS_BASE = f"https://{COLLAPS_HOST}"
MAX_BODY = 512 * 1024
CACHE_TTL = 120
CACHE_SIZE = 128
# Fixed destinations: the upstream response must not turn this into an open proxy.
PLAYER_HOSTS = ("stravers.live", "gorodyshka.link", "obrut.show", "nextembed.ws", "shortener2.link")
# reyhoho (and its kurolesya.link Veoveo) removed 03.11: the API answers 504 from
# Cloudflare, and the pool waited for it on every lookup — up to 10.5 s per film.
SOURCE_URLS = {"fbp": API_BASE, "collaps": COLLAPS_BASE, "turbo": TURBO_API_BASE}
# A source needs its lookup (up to 6 s) plus an embed probe (up to 4 s).
# A 4 s outer deadline discarded healthy first visits before they completed.
SOURCE_TIMEOUT = 10.5


def allowed_embed(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and (host == COLLAPS_HOST
                     or any(host == base or host.endswith("." + base) for base in PLAYER_HOSTS)))
    except (TypeError, ValueError):
        return False


def is_turbo_embed(url):
    if not allowed_embed(url):
        return False
    host = urlparse(url).hostname
    return host == "obrut.show" or host.endswith(".obrut.show")


def page_metadata(page):
    # Alloha's publicly rendered mediaMetadata has the film name and year.
    match = re.search(r'"mediaMetadata"\s*:\s*(\{\s*"title"\s*:\s*"(?:\\.|[^"\\])*"\s*\})', page)
    title = ""
    if match:
        try:
            title = json.loads(match[1]).get("title", "")
        except (ValueError, AttributeError):
            pass
    if not title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = html.unescape(match[1]).strip() if match else ""
    if title.lower() in ("player", "video player", "ошибка!", "error", ""):
        return {}
    is_series = bool(re.search(r'\(\d+\s+сезон\)|"type"\s*:\s*"serial"|"episode"\s*:\s*"?\d+', page, re.I))
    title = re.sub(r"\s*\(\d+\s+сезон\).*?$", "", title, flags=re.I).strip()
    year_match = re.search(r"\s*\((19\d{2}|20\d{2})\)$", title)
    year = year_match[1] if year_match else ""
    if year_match:
        title = title[:year_match.start()].strip()
    return {"title": title[:300], "year": year, "type": "TV_SERIES" if is_series else "FILM"}


async def read_limited(response):
    chunks, size = [], 0
    async for chunk in response.content.iter_chunked(64 * 1024):
        size += len(chunk)
        if size > MAX_BODY:
            raise ValueError("player response too large")
        chunks.append(chunk)
    return b"".join(chunks)


class SourceUnavailable(Exception):
    pass


class MovieSources:
    def __init__(self, source="fbp"):
        # Only fixed public API destinations; callers cannot supply a proxy URL.
        if source not in SOURCE_URLS:
            raise ValueError("unknown player source")
        self.source = source
        self.api_base = SOURCE_URLS[source]
        self.cache = OrderedDict()
        self.pending = {}
        # Two simultaneous cold connections to the Turbo embed host can time
        # out and demote a working player. Reuse one connection for probes.
        # Lookups, other source groups and playback stay independent.
        self.probe_slots = asyncio.Semaphore(1 if source == "turbo" else 4)

    async def get(self, kp_id, session, headers):
        if not re.fullmatch(r"[1-9]\d{0,11}", str(kp_id)):
            raise ValueError("invalid Kinopoisk ID")
        kp_id = str(kp_id)
        cached = self.cache.get(kp_id)
        if cached and cached[0] > time.monotonic():
            self.cache.move_to_end(kp_id)
            return cached[1]
        if kp_id not in self.pending:
            task = asyncio.create_task(self._load(kp_id, session, headers))
            self.pending[kp_id] = task
            task.add_done_callback(lambda finished: self._finished(kp_id, finished))
        return await asyncio.shield(self.pending[kp_id])

    def _finished(self, kp_id, task):
        if self.pending.get(kp_id) is task:
            self.pending.pop(kp_id, None)
        # A cancelled client must not leave an unobserved task exception.
        if not task.cancelled():
            task.exception()

    async def _load(self, kp_id, session, headers):
        try:
            if self.source == "turbo":
                results = await self._lookup_turbo(kp_id, session, headers)
            elif self.source == "collaps":
                results = await self._direct_collaps(kp_id, session, headers)
            else:
                results = await self._lookup_embeds(kp_id, session, headers)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            raise SourceUnavailable(type(error).__name__) from error

        # Prefer the summary with year; the current series title can include episode text.
        summaries = [metadata for _, metadata in results if metadata]
        summary = next((item for item in summaries if item.get("year")), summaries[0] if summaries else {})
        if any(item.get("type") == "TV_SERIES" for item in summaries):
            summary = {**summary, "type": "TV_SERIES"}
        result = {"kp_id": kp_id, **summary, "providers": [p for p, _ in results], "source": self.source}
        self.cache[kp_id] = (time.monotonic() + CACHE_TTL, result)
        self.cache.move_to_end(kp_id)
        while len(self.cache) > CACHE_SIZE:
            self.cache.popitem(last=False)
        return result

    async def _direct_collaps(self, kp_id, session, headers):
        # The public embed takes a Kinopoisk ID directly. Its HTML is the
        # availability check, so a separate lookup and probe are unnecessary.
        url = f"{self.api_base}/embed/kp/{kp_id}"
        async with self.probe_slots:
            async with session.get(
                url, headers={**headers, "Accept": "text/html"},
                timeout=aiohttp.ClientTimeout(total=5, connect=2), allow_redirects=False,
            ) as response:
                if response.status == 404:
                    return []
                if response.status != 200:
                    raise SourceUnavailable(f"embed HTTP {response.status}")
                if "text/html" not in response.headers.get("Content-Type", "").lower():
                    raise SourceUnavailable("embed is not HTML")
                page = (await read_limited(response)).decode("utf-8", "replace")
        if "player-venom" not in page or "/js/listen-player.js" not in page:
            raise SourceUnavailable("unrecognized Collaps embed")
        return [({"type": "Collaps", "iframeUrl": url, "translations": []}, page_metadata(page))]

    async def _fetch_providers(self, url, kp_id, session, headers, timeout=6):
        async with session.get(
            url, params={"kinopoisk": kp_id}, headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout, connect=2), allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise SourceUnavailable(f"lookup HTTP {response.status}")
            data = json.loads(await read_limited(response))
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise SourceUnavailable("invalid lookup response")
        if data.get("error"):
            raise SourceUnavailable("lookup reported an error")
        providers = data["data"]
        if any(not isinstance(p, dict) for p in providers) or len(providers) > 20:
            raise SourceUnavailable("invalid provider list")
        return providers

    async def _lookup_turbo(self, kp_id, session, headers):
        failed = False
        for endpoint in TURBO_LOOKUPS:
            host = urlparse(endpoint).hostname
            try:
                providers = await self._fetch_providers(endpoint, kp_id, session, headers, timeout=3)
                candidate = next((p for p in providers
                                  if str(p.get("type", "")).lower() == "turbo"
                                  and p.get("success") is not False
                                  and is_turbo_embed(p.get("iframeUrl"))), None)
                if candidate is None:
                    continue
                result = await self._probe({**candidate, "type": "Turbo"}, session, headers)
                if result:
                    return [result]
                failed = True
                print(f"[sources] Turbo lookup {host}: embed did not pass the probe")
            except (SourceUnavailable, aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                failed = True
                reason = error if isinstance(error, SourceUnavailable) else type(error).__name__
                print(f"[sources] Turbo lookup {host}: {reason}")
        if failed:
            raise SourceUnavailable("Turbo lookup incomplete")
        return []

    async def _lookup_embeds(self, kp_id, session, headers):
        providers = await self._fetch_providers(f"{self.api_base}/api/players", kp_id, session, headers)
        # Keep the verified Veoveo host; older endpoints stay excluded.
        providers = [p for p in providers if str(p.get("type", "")).lower() != "veoveo"
                     or urlparse(str(p.get("iframeUrl", ""))).hostname == "player.shortener2.link"]
        results = await asyncio.gather(*(self._probe(p, session, headers) for p in providers))
        live = [result for result in results if result]
        if providers and not live:
            raise SourceUnavailable("no reachable embeds")
        return live

    async def _probe(self, provider, session, headers):
        url = provider.get("iframeUrl")
        if not allowed_embed(url) or provider.get("success") is False:
            print(f"[sources] {provider.get('type', 'unknown')}: unsupported or empty embed")
            return None
        # Same referrer as the public integration. No scripts are executed server-side.
        page_headers = {**headers, "Accept": "text/html", "Referer": self.api_base + "/"}
        translations = provider.get("translations", [])
        if not isinstance(translations, list):
            translations = []
        cleaned = {**provider, "translations": [t for t in translations
                   if isinstance(t, dict) and allowed_embed(t.get("iframeUrl"))]}
        host = (urlparse(url).hostname or "").lower()
        browser_turbo = str(provider.get("type", "")).lower() == "turbo" and is_turbo_embed(url)

        def unverified(reason):
            # A server-side probe is not playback. A temporary network error
            # must not remove a valid Turbo candidate from the browser's list.
            print(f"[sources] Turbo: {reason}; browser playback not verified")
            return {**cleaned, "browserOnly": True, "probeIssue": reason}, {}

        def failed(error):
            print(f"[sources] {provider.get('type')}: embed {type(error).__name__}")
            if browser_turbo and isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError)):
                return unverified(type(error).__name__)
            return None

        # A path around network blocking resets an occasional TLS handshake,
        # and the browser simply reconnects; so a dropped connection gets one
        # quick retry. Timeouts are not retried: a dead server must not add
        # seconds to every film.
        for attempt in range(2):
            try:
                async with self.probe_slots:
                    for _ in range(3):
                        async with session.get(url, headers=page_headers, allow_redirects=False,
                                               timeout=aiohttp.ClientTimeout(total=4, connect=2)) as response:
                            # Veoveo's first visit sets a cookie and redirects on the
                            # same host. Validate every hop; never follow arbitrary URLs.
                            if response.status in (301, 302, 303, 307, 308):
                                location = response.headers.get("Location")
                                target = urljoin(url, location) if location else ""
                                if not allowed_embed(target) or urlparse(target).hostname.lower() != host:
                                    raise ValueError("untrusted embed redirect")
                                url = target
                                continue
                            # Turbo's HTTP 403 probe can still play in Electron.
                            if browser_turbo and (response.status in (403, 408, 429) or response.status >= 500):
                                return unverified(f"probe HTTP {response.status}")
                            if response.status != 200:
                                print(f"[sources] {provider.get('type')}: embed HTTP {response.status}")
                                return None
                            if "text/html" not in response.headers.get("Content-Type", "").lower():
                                print(f"[sources] {provider.get('type')}: embed is not HTML")
                                return None
                            page = (await read_limited(response)).decode("utf-8", "replace")
                            return cleaned, page_metadata(page)
                    raise ValueError("too many embed redirects")
            except aiohttp.ClientConnectorError as error:
                if attempt == 0 and not isinstance(error, aiohttp.ClientSSLError):
                    continue
                return failed(error)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                return failed(error)


class PlayerSourcePool:
    """Ask every player API together; one dead API cannot hide the others.

    Each source has its own deadline. New independent aggregators are added
    to the list; the first one that answers names the result.
    """
    def __init__(self, sources=None):
        self.sources = sources if sources is not None else [
            (MovieSources("turbo"), SOURCE_TIMEOUT), (MovieSources(), SOURCE_TIMEOUT),
            (MovieSources("collaps"), 5.5)
        ]

    async def get(self, kp_id, session, headers):
        if not re.fullmatch(r"[1-9]\d{0,11}", str(kp_id)):
            raise ValueError("invalid Kinopoisk ID")

        async def attempt(source, timeout):
            try:
                return await asyncio.wait_for(source.get(kp_id, session, headers), timeout)
            except (SourceUnavailable, asyncio.TimeoutError) as error:
                print(f"[sources] {source.source}: {type(error).__name__}: {error}")
                return error

        results = await asyncio.gather(*(attempt(source, timeout) for source, timeout in self.sources))
        available = [result for result in results if isinstance(result, dict)]
        if not available:
            raise SourceUnavailable("all fast player APIs unavailable")
        providers, seen = [], set()
        for result in available:
            for provider in result["providers"]:
                url = provider["iframeUrl"]
                if url not in seen:
                    providers.append(provider)
                    seen.add(url)
        if not providers and len(available) < len(results):
            raise SourceUnavailable("player lookup incomplete: a source is unavailable")
        named = [result for result in available if result.get("title")]
        metadata = next((result for result in named if result.get("year")), (named or available)[0])
        # Keep the existing frontend group ID.
        return {**metadata, "kp_id": str(kp_id), "providers": providers, "source": "fbp",
                "origins": [result["source"] for result in available]}
