import unittest
from unittest.mock import patch

import app


class CCTVPreviewRouteTests(unittest.TestCase):
    def test_new_preview_request_replaces_previous_session(self):
        sessions = []

        def fake_preview_frames(stop_event):
            def frames():
                sessions.append(stop_event)
                while not stop_event.is_set():
                    yield b"\xff\xd8test-frame\xff\xd9"

            return frames()

        client = app.app.test_client()
        with client.session_transaction() as session:
            session["logged_in"] = True

        with patch.object(app.shutil, "which", return_value="ffmpeg"), patch.object(
            app.cctv, "preview_frames", side_effect=fake_preview_frames
        ):
            previous = client.get("/api/cctv/preview.mjpg", buffered=False)
            self.assertIn(b"--frame", next(previous.response))

            current = client.get("/api/cctv/preview.mjpg", buffered=False)
            self.assertEqual(current.status_code, 200)
            self.assertTrue(sessions[0].is_set())

            previous.close()
            self.assertIn(b"--frame", next(current.response))
            self.assertFalse(sessions[1].is_set())
            current.close()


if __name__ == "__main__":
    unittest.main()
