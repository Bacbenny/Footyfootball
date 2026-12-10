import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch

import scraper


class ScraperTests(unittest.TestCase):
    def setUp(self):
        self.proxy_env = patch.dict(scraper.os.environ, {"VN_PROXY": ""})
        self.proxy_env.start()
        self.addCleanup(self.proxy_env.stop)
        self.proxy_value = patch.object(scraper, "VN_PROXY", None)
        self.proxy_value.start()
        self.addCleanup(self.proxy_value.stop)

    def test_signature_is_url_safe_base64_md5(self):
        self.assertEqual(scraper.md5_base64url("abc"), "kAFQmDzST7DWlj99KOF_cg")

    def test_signed_params_preserve_extra_values(self):
        with patch.object(scraper.time, "time", return_value=1_700_000_000):
            params = scraper.build_signed_params("/navigation/page/home", {"page": 2})
        self.assertEqual(params["page"], 2)
        self.assertEqual(params["e"], 1_700_003_600)
        self.assertEqual(params["version"], scraper.APP_VERSION)
        self.assertNotIn("=", params["st"])
        self.assertNotIn("/", params["st"])

    def test_block_request_uses_current_signed_endpoint(self):
        response = Mock(ok=True)
        response.json.return_value = {"status": True, "data": {"items": None}}
        session = Mock()
        curl_client = Mock()
        curl_client.get.return_value = response

        with patch.object(scraper.time, "time", return_value=1_700_000_000), patch.object(
            scraper, "curl_requests_module", return_value=curl_client
        ):
            url = scraper.build_block_highlight_url()
            scraper.block_highlight_request(session)

        self.assertIn("/navigation/block/highlight/632f01322089bd00e5c5ed3d?", url)
        self.assertIn("block_type=horizontal_slider", url)
        self.assertIn("st=", url)
        self.assertIn("e=1700003600", url)
        self.assertIn("drm=1", url)
        self.assertIn("version=8.8.23", url)
        self.assertIn("Microsoft Edge Simulate", parse_qs(urlparse(url).query)["device"][0])
        request_headers = curl_client.get.call_args.kwargs["headers"]
        self.assertEqual(request_headers["User-Agent"], scraper.USER_AGENT)
        self.assertEqual(request_headers["Referer"], "https://fptplay.vn/")
        self.assertEqual(request_headers["Origin"], "https://fptplay.vn")
        curl_client.get.assert_called_once_with(
            url,
            headers=request_headers,
            impersonate="chrome120",
            timeout=30,
        )

    def test_request_options_uses_active_socks_proxy(self):
        with patch.object(scraper, "ACTIVE_PROXY_URL", "socks5://user:pass@proxy.test:443"):
            self.assertEqual(
                scraper.request_options(),
                {
                    "proxies": {
                        "http": "socks5://user:pass@proxy.test:443",
                        "https": "socks5://user:pass@proxy.test:443",
                    }
                },
            )

    def test_configured_proxy_urls_parses_host_port_username_password(self):
        with patch.object(scraper, "VN_PROXY", "proxy.test:8080:user:pass"):
            self.assertEqual(
                scraper.configured_proxy_urls(),
                [
                    "http://user:pass@proxy.test:8080",
                    "socks5://user:pass@proxy.test:8080",
                ],
            )

    def test_request_options_normalizes_raw_vn_proxy(self):
        with patch.object(scraper, "VN_PROXY", "proxy.test:8080:user:pass"):
            self.assertEqual(
                scraper.request_options(),
                {"proxies": {
                    "http": "http://user:pass@proxy.test:8080",
                    "https": "http://user:pass@proxy.test:8080",
                }},
            )

    def test_mask_proxy_hides_credentials(self):
        self.assertEqual(
            scraper.mask_proxy("http://user:pass@proxy.test:8080"),
            "http://proxy.test:8080",
        )

    def test_select_working_proxy_falls_back_to_socks(self):
        calls = []

        def fake_request(session):
            calls.append(scraper.ACTIVE_PROXY_URL)
            if scraper.ACTIVE_PROXY_URL.startswith("http://"):
                raise RuntimeError("blocked")
            return {"data": {"items": [{"id": "1"}]}}

        with patch.object(scraper, "VN_PROXY", "proxy.test:8080:user:pass"), \
             patch.object(scraper, "ACTIVE_PROXY_URL", None), \
             patch.object(scraper, "ensure_socks_support"), \
             patch.object(scraper, "block_highlight_request", side_effect=fake_request):
            scraper.select_working_proxy(Mock())
            self.assertEqual(scraper.ACTIVE_PROXY_URL, "socks5://user:pass@proxy.test:8080")
        self.assertEqual(len(calls), 2)

    def test_select_working_proxy_fails_when_no_items(self):
        with patch.object(scraper, "VN_PROXY", "proxy.test:8080:user:pass"), \
             patch.object(scraper, "ACTIVE_PROXY_URL", None), \
             patch.object(scraper, "ensure_socks_support"), \
             patch.object(scraper, "block_highlight_request",
                          return_value={"data": {"items": []}}):
            with self.assertRaisesRegex(RuntimeError, "No working VN proxy"):
                scraper.select_working_proxy(Mock())


    def test_block_items_parser_extracts_events(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "event-1",
                        "type": "event",
                        "title": "Heineken Pickleball World Cup 2026",
                    }
                ],
            }
        }
        events = scraper.find_block_items(payload)
        self.assertEqual(
            events,
            [
                {
                    "id": "event-1",
                    "type": "tv",
                    "title": "Heineken Pickleball World Cup 2026",
                    "stream_id": "event-1",
                }
            ],
        )
        self.assertEqual(scraper.find_block_items({"data": {"items": None}}), [])

    def test_event_detail_request_uses_signed_browser_endpoint(self):
        response = Mock(ok=True)
        response.json.return_value = {"status": True, "data": {"id": "epl-hn-01-4k"}}
        curl_client = Mock()
        curl_client.get.return_value = response
        session = Mock()

        with patch.object(scraper.time, "time", return_value=1_700_000_000), patch.object(
            scraper, "curl_requests_module", return_value=curl_client
        ):
            scraper.event_detail_request(session, "6ac8670d9135ce1a26fab7a8")

        url = curl_client.get.call_args.args[0]
        parsed = urlparse(url)
        query = parse_qs(parsed.query, keep_blank_values=True)
        self.assertEqual(
            parsed.path,
            "/api/v7.1_w/event/detail/6ac8670d9135ce1a26fab7a8",
        )
        self.assertEqual(
            query["device"],
            ["Google Chrome(version%3A154.0.8037.99)"],
        )
        self.assertEqual(query["version"], ["8.8.23"])
        self.assertEqual(query["e"], ["1700003600"])
        self.assertIn("st", query)

    def test_block_items_keep_separate_playback_target(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "6ac012345678901234567890",
                        "type": "event",
                        "title": "Trận đấu sắp diễn ra",
                        "channel_id": "event-18",
                    }
                ]
            }
        }

        self.assertEqual(
            scraper.find_block_items(payload),
            [
                {
                    "id": "6ac012345678901234567890",
                    "type": "tv",
                    "title": "Trận đấu sắp diễn ra",
                    "stream_id": "event-18",
                }
            ],
        )

    def test_block_items_without_mapping_have_no_playback_target(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "6ac9bdcc20197000bf5a94fc",
                        "type": "event",
                        "title": "Trận đấu",
                    }
                ]
            }
        }

        self.assertIsNone(scraper.find_block_items(payload)[0]["stream_id"])

    def test_block_items_keep_nested_typed_playback_target(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "event-record-1",
                        "type": "event",
                        "title": "Trận đấu",
                        "playback": {"id": "event-18", "type": "tv"},
                    }
                ]
            }
        }

        event = scraper.find_block_items(payload)[0]
        self.assertEqual(event["id"], "event-record-1")
        self.assertEqual(event["type"], "tv")
        self.assertEqual(event["stream_id"], "event-18")

    def test_event_number_target_uses_observed_tv_route(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "event-18",
                        "type": "event",
                        "title": "FPT live event",
                    }
                ]
            }
        }

        event = scraper.find_block_items(payload)[0]
        self.assertEqual(event["type"], "tv")
        self.assertEqual(event["stream_id"], "event-18")

    def test_event_detail_resolves_tv_id_only_with_stream_profiles(self):
        playable_detail = {
            "status": True,
            "data": {
                "id": "epl-hn-01-4k",
                "type": "event",
                "title": "Super Sunday vòng 6",
                "stream_profiles": [{"name": "480p", "manifest_id": "profile-1"}],
            },
        }
        self.assertEqual(
            scraper.find_event_detail_playback_target(playable_detail),
            ("tv", "epl-hn-01-4k"),
        )

        no_profiles = {
            "status": True,
            "data": {"id": "epl-hn-01-4k", "type": "event", "stream_profiles": []},
        }
        self.assertIsNone(scraper.find_event_detail_playback_target(no_profiles))

        mongo_id_with_profiles = {
            "status": True,
            "data": {
                "id": "6ac8670d9135ce1a26fab7a8",
                "type": "event",
                "stream_profiles": [{"name": "480p", "manifest_id": "profile-1"}],
            },
        }
        self.assertIsNone(
            scraper.find_event_detail_playback_target(mongo_id_with_profiles)
        )

    def test_build_playlist_uses_block_items_and_streams(self):
        block_payload = {
            "status": True,
            "data": {
                "items": [
                    {
                        "id": "event-1",
                        "type": "event",
                        "title": "Sự kiện thể thao",
                    }
                ]
            },
        }
        stream_payload = {
            "data": {
                "url": "https://cdn.example.test/event-1/master.m3u8",
            }
        }
        session = Mock()
        with patch.object(scraper, "block_highlight_request", return_value=block_payload) as block_request, patch.object(
            scraper, "api_request", return_value=stream_payload
        ) as stream_request:
            playlist = scraper.build_playlist(session)

        self.assertIn('group-title="Sự Kiện FPT",Sự kiện thể thao', playlist)
        self.assertIn("https://cdn.example.test/event-1/master.m3u8", playlist)
        self.assertNotIn("/topic", playlist)
        block_request.assert_called_once_with(session)
        stream_request.assert_called_once()
        self.assertNotIn("st_token", stream_request.call_args.kwargs)
        self.assertEqual(
            stream_request.call_args.args[2],
            "/stream/tv/event-1/adaptive_bitrate",
        )
        self.assertEqual(
            stream_request.call_args.kwargs["params"],
            {
                "data_type": "highlight",
                "enable_preview": 0,
                "stream_profile": 1,
            },
        )

    def test_build_playlist_resolves_separate_tv_stream_id(self):
        block_payload = {
            "status": True,
            "data": {
                "items": [
                    {
                        "id": "6ac012345678901234567890",
                        "type": "event",
                        "title": "Trận đấu",
                        "channel_id": "event-18",
                    }
                ]
            },
        }
        stream_payload = {
            "data": {"url": "https://cdn.example.test/event-18/master.m3u8"}
        }
        session = Mock()
        with patch.object(
            scraper, "block_highlight_request", return_value=block_payload
        ), patch.object(scraper, "api_request", return_value=stream_payload) as request:
            playlist = scraper.build_playlist(session)

        self.assertIn("https://cdn.example.test/event-18/master.m3u8", playlist)
        self.assertEqual(
            request.call_args.args[2],
            "/stream/tv/event-18/adaptive_bitrate",
        )
        self.assertEqual(request.call_args.kwargs["params"]["stream_profile"], 1)

    def test_build_playlist_uses_event_detail_target(self):
        event_id = "6ac8670d9135ce1a26fab7a8"
        block_payload = {
            "status": True,
            "data": {
                "items": [
                    {
                        "id": event_id,
                        "type": "event",
                        "title": "Super Sunday vòng 6",
                    }
                ]
            },
        }
        detail_payload = {
            "status": True,
            "data": {
                "id": "epl-hn-01-4k",
                "type": "event",
                "title": "Super Sunday vòng 6",
                "stream_profiles": [{"name": "480p", "manifest_id": "profile-1"}],
            },
        }
        stream_payload = {
            "data": {"url": "https://cdn.example.test/epl/master.m3u8"}
        }
        session = Mock()
        with patch.object(
            scraper, "block_highlight_request", return_value=block_payload
        ), patch.object(
            scraper, "event_detail_request", return_value=detail_payload
        ) as detail_request, patch.object(
            scraper, "api_request", return_value=stream_payload
        ) as stream_request:
            playlist = scraper.build_playlist(session)

        detail_request.assert_called_once_with(session, event_id)
        self.assertEqual(
            stream_request.call_args.args[2],
            "/stream/tv/epl-hn-01-4k/adaptive_bitrate",
        )
        self.assertIn("https://cdn.example.test/epl/master.m3u8", playlist)

    def test_build_playlist_skips_unresolved_event_instead_of_calling_wrong_route(self):
        event_id = "6ac9bdcc20197000bf5a94fc"
        block_payload = {
            "status": True,
            "data": {
                "items": [
                    {
                        "id": event_id,
                        "type": "event",
                        "title": "Trận đấu",
                    }
                ]
            },
        }
        session = Mock()
        with patch.object(
            scraper, "block_highlight_request", return_value=block_payload
        ), patch.object(
            scraper,
            "event_detail_request",
            return_value={
                "status": True,
                "data": {"id": event_id, "type": "event", "stream_profiles": []},
            },
        ), patch.object(scraper, "api_request") as stream_request:
            with self.assertRaisesRegex(RuntimeError, "no playable streams"):
                scraper.build_playlist(session)

        stream_request.assert_not_called()


    def test_build_playlist_rejects_empty_block_items(self):
        session = Mock()
        with patch.object(
            scraper,
            "block_highlight_request",
            return_value={"status": True, "data": {"items": None}},
        ):
            with self.assertRaisesRegex(RuntimeError, "playlist was not replaced"):
                scraper.build_playlist(session)

    def test_parser_handles_current_item_shape_and_clearkey(self):
        payload = {
            "data": {
                "items": [
                    {
                        "id": "event-1",
                        "type": "event",
                        "title": "Live &amp; Clear",
                        "stream": {
                            "url": "https://cdn.example.test/event-1/master.m3u8",
                            "keyId": "kid-1",
                            "key": "key-1",
                        },
                    }
                ]
            }
        }
        self.assertEqual(
            scraper.find_highlights(payload),
            [
                {
                    "id": "event-1",
                    "type": "tv",
                    "title": "Live &amp; Clear",
                    "stream_id": "event-1",
                }
            ],
        )
        self.assertEqual(
            scraper.find_streams(payload),
            [{"url": "https://cdn.example.test/event-1/master.m3u8", "key_id": "kid-1", "key": "key-1"}],
        )
        self.assertEqual(scraper.clean_title("Live &amp; Clear"), "Live & Clear")

    def test_stream_parser_rejects_embed_and_image_urls(self):
        self.assertTrue(scraper.is_stream_url("https://cdn.example.test/live.mpd", "url"))
        self.assertFalse(scraper.is_stream_url("https://fptplay.vn/embed/event", "url"))
        self.assertFalse(scraper.is_stream_url("https://cdn.example.test/poster.jpg", "url"))

    def test_atomic_write_replaces_only_after_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "playlist.m3u"
            scraper.atomic_write(path, "#EXTM3U\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "#EXTM3U\n")
            self.assertFalse((path.parent / ".playlist.m3u.tmp").exists())

    def test_main_keeps_existing_playlist_when_generation_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "playlist.m3u"
            old_playlist = "#EXTM3U\n# old valid entry\n"
            path.write_text(old_playlist, encoding="utf-8")
            with patch.object(scraper, "OUTPUT_PATH", path), patch.object(
                scraper, "build_playlist", side_effect=RuntimeError("API unavailable")
            ):
                with self.assertRaises(RuntimeError):
                    scraper.main()
            self.assertEqual(path.read_text(encoding="utf-8"), old_playlist)


if __name__ == "__main__":
    unittest.main()
