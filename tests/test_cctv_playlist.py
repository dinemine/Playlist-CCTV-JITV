import os
import tempfile
import unittest

from cctv_rotation import CCTVPlaylistManager, parse_xspf


class FakeClock:
    def __init__(self, value=0):
        self.value = value

    def __call__(self):
        return self.value


class FakeController:
    def __init__(self):
        self.running = False
        self.loaded = []
        self.blank = False
        self.video_healthy = True
        self.health_timeouts = []

    def is_running(self):
        return self.running

    def load_file_and_seek(self, url, seek_seconds=0, loop=False, duration=None):
        self.loaded.append((url, seek_seconds, loop, duration))
        self.running = True
        self.blank = False

    def show_blank(self):
        self.running = False
        self.blank = True

    def has_recent_video_frame(self, no_frame_timeout):
        self.health_timeouts.append(no_frame_timeout)
        return self.video_healthy


class ParseXspfTests(unittest.TestCase):
    def test_reads_cctv_metadata_and_skips_duplicate_or_unsupported_tracks(self):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <playlist version="1" xmlns="http://xspf.org/ns/0/">
          <title>Wilayah Bantul</title>
          <trackList>
            <track>
              <location>rtmp://camera.example/live/one</location>
              <title>One.stream</title>
              <annotation>Alias: Kamera Satu</annotation>
              <annotation>Wilayah: Bantul</annotation>
            </track>
            <track>
              <location>rtmp://camera.example/live/one</location>
              <title>Duplicate</title>
            </track>
            <track>
              <location>file:///tmp/recording.mp4</location>
              <title>Local file</title>
            </track>
            <track>
              <location>https://camera.example/live/two.m3u8</location>
              <title>Kamera Dua</title>
            </track>
          </trackList>
        </playlist>"""

        result = parse_xspf(xml, "fallback.xspf")

        self.assertEqual(result["name"], "Wilayah Bantul")
        self.assertEqual(result["skipped_count"], 2)
        self.assertEqual(result["entries"], [
            {
                "url": "rtmp://camera.example/live/one",
                "label": "Kamera Satu",
                "region": "Bantul",
            },
            {
                "url": "https://camera.example/live/two.m3u8",
                "label": "Kamera Dua",
                "region": "",
            },
        ])

    def test_rejects_non_xspf_and_empty_playlists(self):
        with self.assertRaisesRegex(ValueError, "bukan playlist XSPF"):
            parse_xspf(b"<root/>", "wrong.xml")

        with self.assertRaisesRegex(ValueError, "tidak berisi stream CCTV"):
            parse_xspf(
                b'<playlist xmlns="http://xspf.org/ns/0/"><trackList/></playlist>',
                "empty.xspf",
            )


class PreviewFrameTests(unittest.TestCase):
    def test_extracts_complete_jpeg_frames_and_keeps_partial_frame(self):
        buffer = bytearray(b"noise\xff\xd8frame-one\xff\xd9\xff\xd8frame-two")

        frames = CCTVPlaylistManager._extract_mjpeg_frames(buffer)

        self.assertEqual(frames, [b"\xff\xd8frame-one\xff\xd9"])
        self.assertEqual(buffer, b"\xff\xd8frame-two")

        buffer.extend(b"\xff\xd9")
        self.assertEqual(
            CCTVPlaylistManager._extract_mjpeg_frames(buffer),
            [b"\xff\xd8frame-two\xff\xd9"],
        )


class CCTVPlaylistManagerTests(unittest.TestCase):
    def test_activates_and_rotates_streams_after_dwell_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(100)
            controller = FakeController()
            manager = CCTVPlaylistManager(
                controller,
                os.path.join(directory, "playlists.json"),
                start_worker=False,
                clock=clock,
            )
            manager.set_dwell(5)
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": "North"},
                {"url": "rtmp://camera.example/two", "label": "Two", "region": "South"},
            ])

            self.assertEqual(controller.loaded[-1][0], "rtmp://camera.example/one")
            self.assertTrue(controller.loaded[-1][2])
            self.assertEqual(manager.status()["current"]["label"], "One")
            first_revision = manager.status()["revision"]

            clock.value += 5
            manager._tick()

            self.assertEqual(controller.loaded[-1][0], "rtmp://camera.example/two")
            self.assertEqual(manager.status()["current"]["label"], "Two")
            self.assertGreater(manager.status()["revision"], first_revision)
            self.assertEqual(manager.timeline()["played"], [{"name": "One"}])

    def test_skips_stream_without_frames_and_starts_next_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(100)
            controller = FakeController()
            manager = CCTVPlaylistManager(
                controller,
                os.path.join(directory, "playlists.json"),
                start_worker=False,
                clock=clock,
            )
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
                {"url": "rtmp://camera.example/two", "label": "Two", "region": ""},
            ])

            controller.video_healthy = False
            clock.value += 1
            manager._tick()

            self.assertEqual(controller.health_timeouts[-1], 10)
            self.assertEqual(controller.loaded[-1][0], "rtmp://camera.example/two")
            self.assertEqual(manager.status()["current"]["label"], "Two")
            self.assertIn("tidak menghasilkan frame", manager.status()["error"])
            health = {camera["label"]: camera for camera in manager.status()["camera_health"]}
            self.assertEqual(health["One"]["state"], "offline")
            self.assertIn("frame", health["One"]["reason"])
            self.assertEqual(health["Two"]["state"], "unknown")

    def test_marks_camera_healthy_again_after_frames_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(100)
            controller = FakeController()
            manager = CCTVPlaylistManager(
                controller,
                os.path.join(directory, "playlists.json"),
                start_worker=False,
                clock=clock,
            )
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])

            controller.video_healthy = False
            clock.value += 1
            manager._tick()
            self.assertEqual(manager.status()["camera_health"][0]["state"], "offline")

            controller.video_healthy = True
            clock.value += 1
            manager._tick()
            self.assertEqual(manager.status()["camera_health"][0]["state"], "healthy")

    def test_adds_camera_url_to_active_playlist_and_persists_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "playlists.json")
            controller = FakeController()
            manager = CCTVPlaylistManager(controller, path, start_worker=False)
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])

            result = manager.add_entry(
                " rtsp://camera.example/two ",
                label="Kamera Dua",
                region="Bantul",
            )

            self.assertEqual(result["active_playlist"], "Test")
            self.assertEqual(result["entry"], {
                "url": "rtsp://camera.example/two",
                "label": "Kamera Dua",
                "region": "Bantul",
            })
            self.assertEqual(manager.list_playlists(), {"Test": 2})
            self.assertEqual(manager.status()["current"]["label"], "One")

            restored = CCTVPlaylistManager(controller, path, start_worker=False)
            self.assertEqual(restored.list_playlists(), {"Test": 2})
            self.assertEqual(restored.get_playlist("Test")[1]["label"], "Kamera Dua")

    def test_add_entry_rejects_duplicate_or_unsupported_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = CCTVPlaylistManager(
                FakeController(),
                os.path.join(directory, "playlists.json"),
                start_worker=False,
            )
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])

            with self.assertRaisesRegex(ValueError, "sudah ada"):
                manager.add_entry("rtmp://camera.example/one")
            with self.assertRaisesRegex(ValueError, "harus memakai"):
                manager.add_entry("file:///camera.mp4")
            self.assertEqual(manager.list_playlists(), {"Test": 1})

    def test_add_entry_targets_the_selected_playlist_without_activating_it(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = CCTVPlaylistManager(
                FakeController(),
                os.path.join(directory, "playlists.json"),
                start_worker=False,
            )
            manager.import_playlist("Tujuan", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])
            manager.import_playlist("Aktif", [
                {"url": "rtmp://camera.example/two", "label": "Two", "region": ""},
            ])

            result = manager.add_entry(
                "rtmp://camera.example/three",
                label="Kamera Tiga",
                region="Bantul",
                playlist_name="Tujuan",
            )

            self.assertEqual(result["playlist_name"], "Tujuan")
            self.assertEqual(result["active_playlist"], "Aktif")
            self.assertEqual(manager.list_playlists(), {"Tujuan": 2, "Aktif": 1})
            self.assertEqual(manager.get_playlist("Tujuan")[-1]["label"], "Kamera Tiga")

    def test_does_not_restart_controller_during_ffmpeg_startup_grace(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(100)
            controller = FakeController()
            manager = CCTVPlaylistManager(
                controller,
                os.path.join(directory, "playlists.json"),
                start_worker=False,
                clock=clock,
            )
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])

            controller.running = False
            clock.value += 1
            manager._tick()

            self.assertEqual(len(controller.loaded), 1)
            self.assertEqual(manager.status()["current"]["label"], "One")

    def test_keeps_scanning_when_every_camera_has_no_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(100)
            controller = FakeController()
            manager = CCTVPlaylistManager(
                controller,
                os.path.join(directory, "playlists.json"),
                start_worker=False,
                clock=clock,
            )
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
                {"url": "rtmp://camera.example/two", "label": "Two", "region": ""},
            ])

            controller.video_healthy = False
            clock.value += 10
            manager._tick()
            self.assertEqual(manager.status()["current"]["label"], "Two")

            clock.value += 10
            manager._tick()
            self.assertEqual(manager.status()["current"]["label"], "One")

    def test_deleting_active_playlist_stops_playback_and_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock(1)
            controller = FakeController()
            path = os.path.join(directory, "playlists.json")
            manager = CCTVPlaylistManager(controller, path, start_worker=False, clock=clock)
            manager.import_playlist("Test", [
                {"url": "rtmp://camera.example/one", "label": "One", "region": ""},
            ])

            self.assertTrue(manager.delete_playlist("Test"))

            self.assertTrue(controller.blank)
            self.assertEqual(manager.list_playlists(), {})
            reloaded = CCTVPlaylistManager(controller, path, start_worker=False, clock=clock)
            self.assertEqual(reloaded.list_playlists(), {})


if __name__ == "__main__":
    unittest.main()
