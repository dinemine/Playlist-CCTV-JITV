import threading
import unittest
from unittest.mock import patch

from ffmpeg_controller import FFmpegController, _build_source_cmd


class FakeProcess:
    def poll(self):
        return None


class FFmpegHealthTests(unittest.TestCase):
    def setUp(self):
        self.controller = FFmpegController.__new__(FFmpegController)
        self.controller._lock = threading.RLock()
        self.controller._source_proc = FakeProcess()
        self.controller._source_health_started_at = 100
        self.controller._last_source_frame_at = None
        self.controller._source_frame_count = 0

    def test_source_is_unhealthy_after_timeout_without_video_frames(self):
        with patch("ffmpeg_controller.time.monotonic", return_value=109.9):
            self.assertTrue(self.controller.has_recent_video_frame(10))
        with patch("ffmpeg_controller.time.monotonic", return_value=110):
            self.assertFalse(self.controller.has_recent_video_frame(10))

    def test_new_frame_progress_refreshes_health_timer(self):
        with patch("ffmpeg_controller.time.monotonic", return_value=115):
            self.controller._record_source_frame_progress(
                self.controller._source_proc,
                b"frame= 12",
            )

        with patch("ffmpeg_controller.time.monotonic", return_value=124.9):
            self.assertTrue(self.controller.has_recent_video_frame(10))
        with patch("ffmpeg_controller.time.monotonic", return_value=125):
            self.assertFalse(self.controller.has_recent_video_frame(10))

    def test_ignores_progress_from_replaced_source_process(self):
        previous_source = FakeProcess()
        with patch("ffmpeg_controller.time.monotonic", return_value=115):
            self.controller._record_source_frame_progress(
                previous_source,
                b"frame= 12",
            )

        self.assertIsNone(self.controller._last_source_frame_at)
        self.assertEqual(self.controller._source_frame_count, 0)

    def test_ffmpeg_stream_command_reports_progress_and_recognizes_rtsp(self):
        command = _build_source_cmd(
            "rtsp://camera.example/live",
            0,
            "libx264",
            "25",
            loop=True,
        )

        self.assertIn("-progress", command)
        self.assertIn("pipe:2", command)
        self.assertIn("rtsp://camera.example/live", command)
        self.assertNotIn("-readrate", command)
        self.assertNotIn("-stream_loop", command)


if __name__ == "__main__":
    unittest.main()
