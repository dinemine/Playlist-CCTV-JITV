import unittest
from unittest.mock import patch

import app
import display_service
from display_service import DisplayDataService


CAMERA_DIRECTORY = {
    "data": [
        {
            "url": "rtmp://172.16.16.222:1935/cctv-bantul/SimpangPasebanUtara",
            "title": "SimpangPasebanUtara.stream",
            "alias_name": "Simpang Paseban Utara",
            "ADM4": "34.02.08.2004",
            "enabled": True,
        }
    ]
}

BMKG_FORECAST = {
    "lokasi": {"desa": "Paseban"},
    "data": [
        {
            "cuaca": [[
                {
                    "t": 31,
                    "weather": 1,
                    "weather_desc": "Cerah",
                    "ws": 10.8,
                    "hu": 71,
                    "local_datetime": "2026-12-02 12:00:00",
                }
            ]]
        }
    ],
}


class DisplayDataServiceTests(unittest.TestCase):
    def test_matches_stream_to_alias_and_loads_weather_by_adm4(self):
        service = DisplayDataService()
        with patch.object(
            service,
            "_fetch_json",
            side_effect=[CAMERA_DIRECTORY, BMKG_FORECAST],
        ) as fetch_json:
            result = service.get_display_data({
                "url": "rtmp://103.255.15.222:1935/cctv-bantul/SimpangPasebanUtara.stream",
                "label": "Simpang Paseban Utara",
                "region": "Bantul",
                "index": 2,
            })

        self.assertEqual(result["current"]["label"], "Simpang Paseban Utara")
        self.assertEqual(result["current"]["index"], 2)
        self.assertEqual(result["weather"]["area"], "Paseban")
        self.assertEqual(result["weather"]["temperature"], 31)
        self.assertEqual(result["weather"]["description"], "Cerah")
        self.assertEqual(result["weather"]["wind_speed"], 10.8)
        self.assertEqual(result["weather"]["humidity"], 71)
        self.assertIsNone(result["error"])
        self.assertIn("adm4=34.02.08.2004", fetch_json.call_args_list[1].args[0])

    def test_missing_camera_mapping_returns_fallback_label_and_error(self):
        service = DisplayDataService()
        with patch.object(service, "_fetch_json", return_value={"data": []}):
            result = service.get_display_data({
                "url": "rtmp://example.test/unknown",
                "label": "Kamera tidak terdaftar",
                "region": "",
                "index": 0,
            })

        self.assertEqual(result["current"]["label"], "Kamera tidak terdaftar")
        self.assertIsNone(result["weather"])
        self.assertIn("belum ditemukan", result["error"])

    def test_register_camera_posts_then_verifies_directory_entry(self):
        service = DisplayDataService(
            camera_directory_url="http://directory.test/daftar_kamera",
            camera_create_url="http://directory.test/kamera/tambah",
        )
        camera = {
            "url": "rtmp://camera.example/live/pasar.stream",
            "title": "PasarBantul.stream",
            "alias": "Pasar Bantul",
            "region": "Bantul",
            "adm4": "34.02.08.2003",
            "lat": "-7.884563",
            "lon": "110.331229",
        }
        directory_record = {
            **camera,
            "lat": -7.884563,
            "lon": 110.331229,
            "enabled": True,
        }
        response = patch("display_service.urllib.request.urlopen")
        with response as urlopen, patch.object(
            service,
            "_fetch_json",
            side_effect=[{"data": []}, {"data": [directory_record]}],
        ) as fetch_json:
            urlopen.return_value.__enter__.return_value.read.return_value = b""
            result = service.register_camera(camera)

        self.assertTrue(result["created"])
        self.assertEqual(result["camera"]["alias"], "Pasar Bantul")
        self.assertEqual(fetch_json.call_count, 2)
        posted_request = urlopen.call_args.args[0]
        self.assertEqual(posted_request.full_url, "http://directory.test/kamera/tambah")
        self.assertEqual(
            display_service.urllib.parse.parse_qs(posted_request.data.decode()),
            {
                "name": ["PasarBantul.stream"],
                "alias": ["Pasar Bantul"],
                "region": ["Bantul"],
                "lat": ["-7.884563"],
                "lon": ["110.331229"],
                "adm4": ["34.02.08.2003"],
                "url": ["rtmp://camera.example/live/pasar.stream"],
            },
        )

    def test_register_camera_reuses_matching_directory_entry_without_post(self):
        service = DisplayDataService()
        camera = {
            "url": "rtmp://camera.example/live/pasar.stream",
            "title": "PasarBantul.stream",
            "alias": "Pasar Bantul",
            "region": "Bantul",
            "adm4": "34.02.08.2003",
        }
        with patch.object(
            service,
            "_fetch_json",
            return_value={"data": [{**camera, "enabled": True}]},
        ), patch("display_service.urllib.request.urlopen") as urlopen:
            result = service.register_camera(camera)

        self.assertFalse(result["created"])
        urlopen.assert_not_called()

    def test_register_camera_requires_verified_directory_record(self):
        service = DisplayDataService()
        camera = {
            "url": "rtmp://camera.example/live/pasar.stream",
            "title": "PasarBantul.stream",
            "alias": "Pasar Bantul",
            "region": "Bantul",
            "adm4": "34.02.08.2003",
        }
        with patch.object(
            service,
            "_fetch_json",
            side_effect=[{"data": []}, {"data": []}],
        ), patch("display_service.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b""
            with self.assertRaisesRegex(RuntimeError, "belum menampilkan"):
                service.register_camera(camera)

    def test_register_camera_rejects_invalid_adm4_before_network_access(self):
        service = DisplayDataService()
        with patch.object(service, "_fetch_json") as fetch_json:
            with self.assertRaisesRegex(ValueError, "ADM4"):
                service.register_camera({
                    "url": "rtmp://camera.example/live/pasar.stream",
                    "title": "PasarBantul.stream",
                    "alias": "Pasar Bantul",
                    "region": "Bantul",
                    "adm4": "invalid",
                })
        fetch_json.assert_not_called()

    def test_display_pages_and_status_api_are_public_and_separate(self):
        client = app.app.test_client()
        with patch.object(app.cctv, "status", return_value={
            "current": None,
            "revision": 17,
            "has_schedule_today": False,
            "total_entries_today": 0,
        }), patch.object(app.display_data, "get_display_data", return_value={
            "current": None,
            "weather": None,
            "error": None,
        }) as get_display_data:
            alias_response = client.get("/cctv")
            self.assertEqual(alias_response.status_code, 200)
            self.assertIn(b'id="alias-name"', alias_response.data)
            self.assertIn(b'alias_display.css', alias_response.data)
            self.assertNotIn(b'weather-metrics', alias_response.data)

            weather_response = client.get("/cuaca")
            self.assertEqual(weather_response.status_code, 200)
            self.assertIn(b'id="weather-temperature"', weather_response.data)
            self.assertIn(b'weather_display.css', weather_response.data)
            self.assertNotIn(b'alias-banner', weather_response.data)

            combined_response = client.get("/monitor")
            self.assertEqual(combined_response.status_code, 200)
            self.assertIn(b'id="camera-name"', combined_response.data)
            status_response = client.get("/api/display/status")
            self.assertEqual(status_response.status_code, 200)
            self.assertEqual(status_response.json["revision"], 17)
            self.assertFalse(get_display_data.called)
            weather_response = client.get("/api/display/weather")
            self.assertEqual(weather_response.status_code, 200)
            self.assertEqual(weather_response.json["revision"], 17)
            get_display_data.assert_called_once()

    def test_camera_api_returns_alias_without_loading_weather(self):
        client = app.app.test_client()
        current = {
            "url": "rtmp://example.test/camera",
            "label": "Kamera A",
            "region": "Bantul",
            "index": 0,
        }
        with patch.object(app.cctv, "status", return_value={
            "current": current,
            "revision": 8,
        }), patch.object(
            app.display_data,
            "get_camera_data",
            return_value={
                "current": {
                    "label": "Alias Kamera A",
                    "source_label": "Kamera A",
                    "region": "Bantul",
                    "index": 0,
                    "adm4": "34.02.08.2004",
                },
                "error": None,
            },
        ) as get_camera_data, patch.object(app.display_data, "get_display_data") as get_display_data:
            response = client.get("/api/display/camera")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["current"]["label"], "Alias Kamera A")
        self.assertEqual(response.json["revision"], 8)
        self.assertNotIn("adm4", response.json["current"])
        get_camera_data.assert_called_once_with(current)
        get_display_data.assert_not_called()

    def test_dashboard_links_to_separate_public_outputs(self):
        client = app.app.test_client()
        with client.session_transaction() as browser_session:
            browser_session["logged_in"] = True

        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/cuaca"', response.data)
        self.assertIn(b'href="/cctv"', response.data)
        self.assertIn(b'id="manual-cctv-form"', response.data)
        self.assertEqual(response.data.count(b'target="_blank"'), 2)

    def test_add_cctv_url_endpoint_requires_login_and_returns_added_entry(self):
        client = app.app.test_client()
        payload = {
            "url": "rtsp://camera.example/live",
            "title": "KameraUtara.stream",
            "alias": "Kamera Utara",
            "region": "Bantul",
            "adm4": "34.02.08.2003",
            "lat": "-7.88",
            "lon": "110.33",
            "playlist_name": "Test",
        }
        self.assertEqual(client.post("/api/cctv/entries", json=payload).status_code, 302)

        with client.session_transaction() as browser_session:
            browser_session["logged_in"] = True
        with patch.object(app.cctv, "prepare_entry", return_value={
            "playlist_name": "Test",
            "entry": {},
        }) as prepare_entry, patch.object(app.display_data, "register_camera", return_value={
            "created": True,
            "camera": {
                "url": payload["url"],
                "alias": payload["alias"],
                "region": payload["region"],
            },
        }) as register_camera, patch.object(app.cctv, "add_entry", return_value={
            "playlist_name": "Test",
            "active_playlist": "Other",
            "entry": {
                "url": payload["url"],
                "label": payload["alias"],
                "region": payload["region"],
            },
        }) as add_entry:
            response = client.post("/api/cctv/entries", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["entry"]["label"], "Kamera Utara")
        self.assertTrue(response.json["camera_created"])
        prepare_entry.assert_called_once_with(
            payload["url"],
            payload["alias"],
            payload["region"],
            "Test",
        )
        register_camera.assert_called_once_with({
            "url": payload["url"],
            "title": payload["title"],
            "alias": payload["alias"],
            "region": payload["region"],
            "adm4": payload["adm4"],
            "lat": payload["lat"],
            "lon": payload["lon"],
        })
        add_entry.assert_called_once_with(
            payload["url"],
            payload["alias"],
            payload["region"],
            playlist_name="Test",
        )

    def test_public_display_preview_stream_does_not_require_login(self):
        client = app.app.test_client()
        with patch.object(app.shutil, "which", return_value="ffmpeg"), patch.object(
            app.cctv,
            "preview_frames",
            return_value=(frame for frame in [b"\xff\xd8frame\xff\xd9"]),
        ):
            response = client.get("/api/display/preview.mjpg", buffered=False)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"--frame", next(response.response))
            response.close()


if __name__ == "__main__":
    unittest.main()
