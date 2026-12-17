"""Public-source integration against a local HTTP server, no user data."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from movie_sources import MovieSources, PlayerSourcePool, SourceUnavailable, allowed_embed, page_metadata


class MetadataTests(unittest.TestCase):
    def test_serial_title_without_episode_suffix(self):
        self.assertEqual(page_metadata('<title>Кухня (6 сезон) - 101 серия</title>'),
                         {"title": "Кухня", "year": "", "type": "TV_SERIES"})

    def test_movie_with_null_episode_is_not_a_series(self):
        encoded = json.dumps({"title": "Интерстеллар (2014)"})
        page = f'<title>Player</title>"mediaMetadata":{encoded},"episode":null'
        self.assertEqual(page_metadata(page), {"title": "Интерстеллар", "year": "2014", "type": "FILM"})

    def test_generic_player_title_is_not_a_movie_name(self):
        self.assertEqual(page_metadata('<title>Video Player</title>'), {})

    def test_fixed_embed_destinations(self):
        self.assertTrue(allowed_embed("https://api.nextembed.ws/embed/movie/14"))
        self.assertTrue(allowed_embed("https://player.shortener2.link/balancer-api/iframe"))
        # kurolesya.link was the dead reyhoho reserve; removed from the allowlist 03.11.
        self.assertFalse(allowed_embed("https://kurolesya.link/balancer-api/iframe"))
        for url in ("https://127.0.0.1/", "http://api.nextembed.ws/", "https://api.nextembed.ws.evil.com/",
                    "https://x@api.nextembed.ws/", "https://api.nextembed.ws:8000/", None, {}, 123):
            self.assertFalse(allowed_embed(url), url)

    def test_source_cannot_be_an_arbitrary_url(self):
        with self.assertRaises(ValueError):
            MovieSources("https://127.0.0.1/admin")


class LookupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.api_status = 200
        self.mirror_data = {"data": [
            {"type": "TURBO", "iframeUrl": "https://x.obrut.show/working"},
        ]}
        self.broken_status = 403
        self.redirect_target = "/working"
        self.api_data = {"data": [
            {"type": "Collaps", "iframeUrl": "https://api.nextembed.ws/working",
             "translations": [{"name": "Русский", "iframeUrl": "https://api.nextembed.ws/working"},
                              {"name": "bad", "iframeUrl": "http://127.0.0.1/admin"}]},
            {"type": "Veoveo", "iframeUrl": "https://gorodyshka.link/broken"},
            {"type": "unknown", "iframeUrl": "http://127.0.0.1/admin"},
        ]}
        app = web.Application()

        async def handle(request):
            self.calls.append(request.path)
            if request.path == "/api/players":
                await asyncio.sleep(.03)
                return web.json_response(self.api_data, status=self.api_status)
            if request.path == "/kinobox/api/players":
                return web.json_response(self.mirror_data)
            if request.path == "/embed/kp/687595":
                return web.Response(
                    text='<title>Кухня (6 сезон) - 101 серия</title>'
                         '<script src="/player-venom/player.js"></script>'
                         '<script src="/js/listen-player.js"></script>',
                    content_type="text/html",
                )
            if request.path.startswith("/embed/kp/"):
                return web.Response(status=self.broken_status)
            if request.path == "/working":
                return web.Response(text='<title>Кухня (6 сезон) - 101 серия</title>', content_type="text/html")
            if request.path == "/redirect":
                return web.Response(status=307, headers={"Location": self.redirect_target})
            return web.Response(status=self.broken_status)

        app.router.add_get("/{path:.*}", handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        self.http = aiohttp.ClientSession()
        self.service = MovieSources()

        class RoutedSession:
            def get(inner_self, url, **kwargs):
                from urllib.parse import urlparse
                return self.http.get(self.base + urlparse(url).path, **kwargs)

        self.session = RoutedSession()

    async def asyncTearDown(self):
        await self.http.close()
        await self.runner.cleanup()

    async def get(self):
        return await self.service.get("687595", self.session, {})

    async def test_only_reachable_embeds_are_returned(self):
        result = await self.get()
        self.assertEqual(result["title"], "Кухня")
        self.assertEqual([p["type"] for p in result["providers"]], ["Collaps"])
        self.assertEqual(len(result["providers"][0]["translations"]), 1)
        self.assertNotIn("/admin", self.calls)

    async def test_turbo_uses_primary_and_shares_inflight_lookup(self):
        source = MovieSources("turbo")
        self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://x.obrut.show/working"}]}
        results = await asyncio.gather(*(source.get("687595", self.session, {}) for _ in range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["providers"][0]["type"], "Turbo")
        self.assertEqual(self.calls, ["/api/players", "/working"])

    async def test_turbo_serializes_embed_checks_for_different_movies(self):
        source = MovieSources("turbo")
        active = peak = 0

        @asynccontextmanager
        async def get(url, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            try:
                await asyncio.sleep(0)
                yield SimpleNamespace(status=403)
            finally:
                active -= 1

        session = SimpleNamespace(get=get)
        urls = ["https://x.obrut.show/film/1", "https://x.obrut.show/film/2"]
        results = await asyncio.gather(*(
            source._probe({"type": "Turbo", "iframeUrl": url}, session, {}) for url in urls
        ))
        self.assertEqual(peak, 1)
        self.assertEqual([result[0]["iframeUrl"] for result in results], urls)

    async def test_turbo_tries_mirror_on_failure_without_probing_other_hosts(self):
        source = MovieSources("turbo")
        for status in (200, 503):
            with self.subTest(status=status):
                source.cache.clear()
                self.calls.clear()
                self.api_status = status
                self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://api.nextembed.ws/unauthorized"}]}
                result = await source.get("687595", self.session, {})
                self.assertEqual(result["providers"][0]["type"], "Turbo")
                self.assertEqual(self.calls, ["/api/players", "/kinobox/api/players", "/working"])

    async def test_turbo_replaces_missing_embed_with_mirror(self):
        source = MovieSources("turbo")
        self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://x.obrut.show/missing"}]}
        self.broken_status = 404
        result = await source.get("687595", self.session, {})
        self.assertEqual(result["providers"][0]["iframeUrl"], "https://x.obrut.show/working")
        self.assertEqual(self.calls, ["/api/players", "/missing", "/kinobox/api/players", "/working"])

    async def test_direct_collaps_uses_one_request_without_fbp(self):
        source = MovieSources("collaps")
        result = await source.get("687595", self.session, {})
        self.assertEqual(result["title"], "Кухня")
        self.assertEqual(result["providers"][0]["iframeUrl"], "https://api.ortified.ws/embed/kp/687595")
        self.assertEqual(await source.get("687595", self.session, {}), result)
        self.assertEqual(self.calls, ["/embed/kp/687595"])

    async def test_direct_collaps_distinguishes_not_found_from_broken_embed(self):
        source = MovieSources("collaps")
        self.broken_status = 404
        self.assertEqual((await source.get("1", self.session, {}))["providers"], [])
        self.broken_status = 200
        with self.assertRaisesRegex(SourceUnavailable, "embed is not HTML"):
            await source.get("2", self.session, {})
        self.broken_status = 503
        with self.assertRaisesRegex(SourceUnavailable, "embed HTTP 503"):
            await source.get("2", self.session, {})

    async def test_metadata_and_player_requests_share_lookup_and_cache(self):
        one, two = await asyncio.gather(self.get(), self.get())
        self.assertEqual(one, two)
        await self.get()
        self.assertEqual(self.calls.count("/api/players"), 1)
        self.assertEqual(self.calls.count("/working"), 1)

    async def test_failed_lookup_is_not_cached_as_empty(self):
        self.api_data = {"error": {"title": "failed"}}
        with self.assertRaises(SourceUnavailable):
            await self.get()
        self.api_data = {"data": []}
        self.assertEqual((await self.get())["providers"], [])
        self.assertEqual(self.calls.count("/api/players"), 2)

    async def test_all_embeds_down_is_not_an_empty_catalogue_result(self):
        self.broken_status = 404
        self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://x.obrut.show/broken"}]}
        with self.assertRaises(SourceUnavailable):
            await self.get()

    async def test_turbo_probe_403_does_not_remove_browser_working_player(self):
        self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://x.obrut.show/broken"}]}
        result = await self.get()
        self.assertEqual(result["providers"][0]["type"], "Turbo")
        self.assertTrue(result["providers"][0]["browserOnly"])

    async def test_probe_exception_is_not_used_for_other_hosts(self):
        self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://api.nextembed.ws/broken"}]}
        with self.assertRaises(SourceUnavailable):
            await self.get()

    async def test_transient_turbo_probe_http_failures_keep_candidate(self):
        for status in (408, 429, 502, 503):
            self.broken_status = status
            self.api_data = {"data": [{"type": "Turbo", "iframeUrl": "https://x.obrut.show/broken"}]}
            self.service.cache.clear()
            result = await self.get()
            self.assertEqual(result["providers"][0]["type"], "Turbo")
            self.assertIn(str(status), result["providers"][0]["probeIssue"])

    async def test_turbo_connection_timeout_does_not_remove_candidate(self):
        provider = {"type": "Turbo", "iframeUrl": "https://x.obrut.show/working"}
        class TimedOutSession:
            def get(self, *args, **kwargs):
                raise asyncio.TimeoutError()
        result = await self.service._probe(provider, TimedOutSession(), {})
        self.assertEqual(result[0]["iframeUrl"], provider["iframeUrl"])
        self.assertTrue(result[0]["browserOnly"])
        # Neither unrelated hosts nor a different provider inherit this rule.
        for other in ({**provider, "type": "Collaps"},
                      {**provider, "iframeUrl": "https://api.nextembed.ws/working"}):
            self.assertIsNone(await self.service._probe(other, TimedOutSession(), {}))

    async def test_dropped_connection_gets_one_quick_retry(self):
        # The router's anti-blocking path resets an occasional TLS handshake;
        # the browser reconnects, so the probe must not mark Turbo down at once.
        provider = {"type": "Turbo", "iframeUrl": "https://x.obrut.show/broken"}
        attempts = []

        class FlakySession:
            def get(inner_self, url, **kwargs):
                attempts.append(url)
                if len(attempts) == 1:
                    raise aiohttp.ClientConnectorError(SimpleNamespace(), ConnectionResetError())
                return self.session.get(url, **kwargs)

        result = await self.service._probe(provider, FlakySession(), {})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(result[0]["probeIssue"], "probe HTTP 403")

    async def test_repeated_reset_marks_turbo_and_timeout_is_not_retried(self):
        provider = {"type": "Turbo", "iframeUrl": "https://x.obrut.show/working"}
        calls = []

        class FailingSession:
            def __init__(inner_self, error):
                inner_self.error = error

            def get(inner_self, *args, **kwargs):
                calls.append(type(inner_self.error).__name__)
                raise inner_self.error

        reset = aiohttp.ClientConnectorError(SimpleNamespace(), ConnectionResetError())
        result = await self.service._probe(provider, FailingSession(reset), {})
        self.assertEqual(result[0]["probeIssue"], "ClientConnectorError")
        self.assertEqual(calls.count("ClientConnectorError"), 2)
        await self.service._probe(provider, FailingSession(asyncio.TimeoutError()), {})
        self.assertEqual(calls.count("TimeoutError"), 1)

    async def test_cancelling_one_consumer_does_not_cancel_other(self):
        one = asyncio.create_task(self.get())
        two = asyncio.create_task(self.get())
        await asyncio.sleep(.01)
        one.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await one
        self.assertEqual((await two)["title"], "Кухня")
        self.assertEqual(self.calls.count("/api/players"), 1)

    async def test_invalid_id_never_contacts_source(self):
        with self.assertRaises(ValueError):
            await self.service.get("../admin", self.session, {})
        self.assertEqual(self.calls, [])

    async def test_primary_veoveo_uses_only_verified_relay_and_same_host_redirect(self):
        self.api_data = {"data": [
            {"type": "Veoveo", "iframeUrl": "https://player.shortener2.link/redirect"},
            {"type": "Veoveo", "iframeUrl": "https://gorodyshka.link/broken"},
        ]}
        result = await self.get()
        self.assertEqual([p["type"] for p in result["providers"]], ["Veoveo"])
        self.assertEqual(self.calls[-2:], ["/redirect", "/working"])
        self.assertNotIn("/broken", self.calls)
        self.service.cache.clear()
        self.redirect_target = "http://127.0.0.1/admin"
        with self.assertRaises(SourceUnavailable):
            await self.get()
        self.assertNotIn("/admin", self.calls)

    # The reyhoho reserve was removed 03.11 (API answers 504). This guard is
    # about redirects in general, so it now runs on the live Veoveo relay.
    async def test_redirect_cannot_escape_to_another_host_or_loop_forever(self):
        self.api_data = {"data": [{"type": "Veoveo", "iframeUrl": "https://player.shortener2.link/redirect"}]}
        for target in ("http://127.0.0.1/admin", "https://api.nextembed.ws/working", "/redirect"):
            self.redirect_target = target
            self.service.cache.clear()
            with self.assertRaises(SourceUnavailable):
                await self.get()
        self.assertNotIn("/admin", self.calls)
        self.assertNotIn("/working", self.calls)
        self.assertLessEqual(self.calls.count("/redirect"), 5)


class PoolTests(unittest.IsolatedAsyncioTestCase):
    """The pool asks the Turbo lookup, FBP and direct Collaps together."""
    def setUp(self):
        self.primary = {"kp_id": "10453010", "source": "fbp", "title": "Железное лёгкое", "providers": [
            {"type": "Turbo", "iframeUrl": "https://x.obrut.show/embed/film"}]}
        self.extra = {"kp_id": "10453010", "source": "extra", "providers": [
            {"type": "Veoveo", "iframeUrl": "https://player.shortener2.link/balancer-api/iframe"}]}
        self.first = SimpleNamespace(source="fbp", get=AsyncMock(return_value=self.primary))
        self.second = SimpleNamespace(source="extra", get=AsyncMock(return_value=self.extra))
        self.pool = PlayerSourcePool([(self.first, 10.5), (self.second, 10.5)])

    async def get(self):
        return await self.pool.get("10453010", None, {})

    def test_production_pool_has_a_source_independent_of_fbp(self):
        sources = PlayerSourcePool().sources
        self.assertEqual([source.source for source, _ in sources], ["turbo", "fbp", "collaps"])

    async def test_players_of_all_sources_are_available_together(self):
        result = await self.get()
        self.assertEqual([p["type"] for p in result["providers"]], ["Turbo", "Veoveo"])
        self.assertEqual(result["origins"], ["fbp", "extra"])
        self.assertEqual(result["source"], "fbp")

    async def test_duplicate_urls_are_not_extra_sources(self):
        self.extra["providers"].append(self.primary["providers"][0])
        self.assertEqual(len((await self.get())["providers"]), 2)

    async def test_first_can_fail_while_second_is_usable(self):
        self.first.get.side_effect = SourceUnavailable("HTTP 502")
        result = await self.get()
        self.assertEqual(result["providers"][0]["type"], "Veoveo")
        self.assertEqual(result["source"], "fbp")

    async def test_failed_source_does_not_hide_another(self):
        self.second.get.side_effect = SourceUnavailable("HTTP 503")
        result = await self.get()
        self.assertEqual(result["providers"], self.primary["providers"])

    async def test_hung_source_has_its_own_bounded_deadline(self):
        async def hanging(*args):
            await asyncio.sleep(20)
        self.second.get.side_effect = hanging
        self.pool.sources[1] = (self.second, .01)
        self.assertEqual((await self.get())["providers"], self.primary["providers"])

    async def test_total_failure_is_not_an_empty_success(self):
        self.first.get.side_effect = SourceUnavailable("offline")
        self.second.get.side_effect = SourceUnavailable("offline")
        with self.assertRaises(SourceUnavailable):
            await self.get()

    async def test_partial_failure_without_any_players_is_not_a_definitive_empty_result(self):
        self.first.get.side_effect = SourceUnavailable("HTTP 502")
        self.extra["providers"] = []
        with self.assertRaisesRegex(SourceUnavailable, "player lookup incomplete"):
            await self.get()

    async def test_bad_id_does_not_call_any_api(self):
        with self.assertRaises(ValueError):
            await self.pool.get("../admin", None, {})
        self.first.get.assert_not_called()
        self.second.get.assert_not_called()
