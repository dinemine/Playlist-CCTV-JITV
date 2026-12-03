import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

from logger import scheduler_logger

__all__ = ["CCTVPlaylistManager", "parse_xspf"]


DEFAULT_DWELL_SECONDS = 30
MIN_DWELL_SECONDS = 5
MAX_DWELL_SECONDS = 3600
NO_FRAME_TIMEOUT_SECONDS = 10
SUPPORTED_SCHEMES = {"http", "https", "rtmp", "rtmps", "rtsp"}


def _children(element, name):
    return [
        child for child in element
        if child.tag.rsplit("}", 1)[-1] == name
    ]


def _supported_stream_url(url):
    if not isinstance(url, str):
        return None
    try:
        parsed_url = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parsed_url.scheme.lower() not in SUPPORTED_SCHEMES or not parsed_url.netloc:
        return None
    return parsed_url


def parse_xspf(raw_xml, fallback_name):
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        raise ValueError(f"XSPF tidak valid: {exc}") from exc

    root_name = root.tag.rsplit("}", 1)[-1]
    root_namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    if root_name != "playlist" or root_namespace not in ("", "http://xspf.org/ns/0/"):
        raise ValueError("Format file bukan playlist XSPF")

    title_element = next(iter(_children(root, "title")), None)
    name = re.sub(r"\s+", " ", (title_element.text if title_element is not None else "") or "").strip()
    if not name:
        name = os.path.splitext(os.path.basename(fallback_name or ""))[0].strip()
    if not name:
        raise ValueError("Nama playlist CCTV tidak ditemukan")
    if len(name) > 120:
        raise ValueError("Nama playlist maksimal 120 karakter")

    track_list = next(iter(_children(root, "trackList")), None)
    if track_list is None:
        raise ValueError("XSPF tidak memiliki trackList")

    entries = []
    seen_urls = set()
    skipped_count = 0
    for track in _children(track_list, "track"):
        location_element = next(iter(_children(track, "location")), None)
        url = (location_element.text if location_element is not None else "") or ""
        url = url.strip()
        parsed_url = _supported_stream_url(url)
        if parsed_url is None or url in seen_urls:
            skipped_count += 1
            continue

        title_element = next(iter(_children(track, "title")), None)
        title = ((title_element.text if title_element is not None else "") or "").strip()
        annotations = [
            (annotation.text or "").strip()
            for annotation in _children(track, "annotation")
        ]
        alias = next(
            (value.split(":", 1)[1].strip() for value in annotations
             if value.lower().startswith("alias:")),
            "",
        )
        region = next(
            (value.split(":", 1)[1].strip() for value in annotations
             if value.lower().startswith("wilayah:")),
            "",
        )
        label = alias or title or parsed_url.path.rstrip("/").rsplit("/", 1)[-1] or url

        entries.append({"url": url, "label": label, "region": region})
        seen_urls.add(url)

    if not entries:
        raise ValueError("XSPF tidak berisi stream CCTV yang didukung")

    return {"name": name, "entries": entries, "skipped_count": skipped_count}


class CCTVPlaylistManager:
    def __init__(self, controller, storage_path, start_worker=True, clock=time.monotonic):
        self.controller = controller
        self.storage_path = storage_path
        self._clock = clock
        self._lock = threading.RLock()
        self._playback_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._playlists = {}
        self._active_name = None
        self._dwell_seconds = DEFAULT_DWELL_SECONDS
        self._current_index = 0
        self._entry_started_at = None
        self._entry_duration = DEFAULT_DWELL_SECONDS
        self._entries_played = 0
        self._generation = 0
        self._loaded_key = None
        self._last_error = None
        self._camera_health = {}

        self._load_state()
        if self._active_name:
            self._entry_started_at = self._clock()
            self._entry_duration = self._dwell_seconds
            self._generation += 1
        if start_worker:
            threading.Thread(target=self._run, daemon=True).start()

    def _load_state(self):
        if not os.path.exists(self.storage_path):
            return
        with open(self.storage_path, encoding="utf-8") as state_file:
            state = json.load(state_file)

        if not isinstance(state, dict) or not isinstance(state.get("playlists", {}), dict):
            raise ValueError("Data playlist CCTV tersimpan tidak valid")
        for name, entries in state.get("playlists", {}).items():
            if not isinstance(name, str) or not isinstance(entries, list):
                raise ValueError("Data playlist CCTV tersimpan tidak valid")
            if not entries:
                raise ValueError(f"Playlist CCTV '{name}' tidak memiliki stream")
            for entry in entries:
                if (
                    not isinstance(entry, dict)
                    or not isinstance(entry.get("url"), str)
                    or not isinstance(entry.get("label"), str)
                    or not isinstance(entry.get("region", ""), str)
                ):
                    raise ValueError(f"Entri playlist CCTV '{name}' tidak valid")
            self._playlists[name] = entries

        active_name = state.get("active_playlist")
        if isinstance(active_name, str) and active_name in self._playlists:
            self._active_name = active_name
        try:
            dwell = int(state.get("dwell_seconds", DEFAULT_DWELL_SECONDS))
        except (TypeError, ValueError):
            dwell = DEFAULT_DWELL_SECONDS
        if MIN_DWELL_SECONDS <= dwell <= MAX_DWELL_SECONDS:
            self._dwell_seconds = dwell

    def _save_state(self):
        state = {
            "playlists": self._playlists,
            "active_playlist": self._active_name,
            "dwell_seconds": self._dwell_seconds,
        }
        directory = os.path.dirname(os.path.abspath(self.storage_path))
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=directory, delete=False
            ) as state_file:
                temporary_path = state_file.name
                json.dump(state, state_file, ensure_ascii=False, indent=2)
            os.replace(temporary_path, self.storage_path)
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)

    def _run(self):
        while not self._stop_event.wait(1):
            self._tick()

    @staticmethod
    def _extract_mjpeg_frames(buffer):
        frames = []
        while True:
            start = buffer.find(b"\xff\xd8")
            if start < 0:
                if len(buffer) > 1:
                    del buffer[:-1]
                break
            if start:
                del buffer[:start]
            end = buffer.find(b"\xff\xd9", 2)
            if end < 0:
                break
            frames.append(bytes(buffer[:end + 2]))
            del buffer[:end + 2]
        return frames

    @staticmethod
    def _read_mjpeg_frames(stdout, frame_queue):
        buffer = bytearray()
        try:
            while True:
                chunk = stdout.read(8192)
                if not chunk:
                    break
                buffer.extend(chunk)
                for frame in CCTVPlaylistManager._extract_mjpeg_frames(buffer):
                    try:
                        frame_queue.put_nowait(frame)
                    except queue.Full:
                        try:
                            frame_queue.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            frame_queue.put_nowait(frame)
                        except queue.Full:
                            pass
        finally:
            try:
                frame_queue.put_nowait(None)
            except queue.Full:
                try:
                    frame_queue.get_nowait()
                    frame_queue.put_nowait(None)
                except queue.Empty:
                    pass

    def _preview_snapshot(self):
        with self._lock:
            entries = self._playlists.get(self._active_name, [])
            if not entries:
                return None
            entry = entries[self._current_index]
            key = (self._active_name, self._generation, self._current_index)
            return key, entry["url"]

    def preview_frames(self, stop_event=None):
        def is_stopped():
            return self._stop_event.is_set() or (
                stop_event is not None and stop_event.is_set()
            )

        def wait_for_stop(timeout):
            if stop_event is None:
                return self._stop_event.wait(timeout)
            return stop_event.wait(timeout) or self._stop_event.is_set()

        failures = 0
        while not is_stopped():
            snapshot = self._preview_snapshot()
            if snapshot is None:
                wait_for_stop(0.5)
                continue

            key, url = snapshot
            process = subprocess.Popen(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-i", url, "-an", "-vf", "fps=6,scale=960:-2",
                    "-c:v", "mjpeg", "-q:v", "6", "-f", "image2pipe", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            frame_queue = queue.Queue(maxsize=1)
            reader = threading.Thread(
                target=self._read_mjpeg_frames,
                args=(process.stdout, frame_queue),
                daemon=True,
            )
            reader.start()
            started_at = time.monotonic()
            changed_source = False
            got_frame = False
            try:
                while not is_stopped():
                    current_snapshot = self._preview_snapshot()
                    if current_snapshot is None or current_snapshot[0] != key:
                        changed_source = True
                        break
                    try:
                        frame = frame_queue.get(timeout=0.5)
                    except queue.Empty:
                        if process.poll() is not None:
                            break
                        if not got_frame and time.monotonic() - started_at >= 15:
                            break
                        continue
                    if frame is None:
                        break
                    got_frame = True
                    failures = 0
                    yield frame
            finally:
                if process.poll() is None:
                    try:
                        process.terminate()
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

            if changed_source:
                failures = 0
                continue
            failures += 1
            if failures >= 3:
                return
            wait_for_stop(1)

    def _tick(self, now=None):
        now = self._clock() if now is None else now
        with self._playback_lock:
            with self._lock:
                entries = self._playlists.get(self._active_name, [])
                should_load = False
                skipped_label = None
                if not entries:
                    should_blank = self._loaded_key is not None
                    key = None
                    entry = None
                else:
                    should_blank = False
                    if self._entry_started_at is None:
                        self._entry_started_at = now
                        self._entry_duration = self._dwell_seconds
                    if now - self._entry_started_at >= self._entry_duration:
                        self._current_index = (self._current_index + 1) % len(entries)
                        self._entries_played += 1
                        self._entry_started_at = now
                        self._entry_duration = self._dwell_seconds
                        self._generation += 1
                    entry = entries[self._current_index]
                    key = (self._active_name, self._generation, self._current_index)
                    health_check = getattr(
                        self.controller, "has_recent_video_frame", None
                    )
                    video_healthy = None
                    if self._loaded_key == key and callable(health_check):
                        video_healthy = health_check(NO_FRAME_TIMEOUT_SECONDS)
                    if video_healthy is False:
                        skipped_label = entry["label"]
                        self._camera_health[entry["url"]] = {
                            "state": "offline",
                            "reason": (
                                f"Tidak menghasilkan frame selama "
                                f"{NO_FRAME_TIMEOUT_SECONDS} detik"
                            ),
                        }
                        self._current_index = (self._current_index + 1) % len(entries)
                        self._entries_played += 1
                        self._entry_started_at = now
                        self._entry_duration = self._dwell_seconds
                        self._generation += 1
                        entry = entries[self._current_index]
                        key = (
                            self._active_name,
                            self._generation,
                            self._current_index,
                        )
                        self._loaded_key = None
                        self._last_error = (
                            f"CCTV '{skipped_label}' tidak menghasilkan frame "
                            f"selama {NO_FRAME_TIMEOUT_SECONDS} detik; "
                            "melewati ke CCTV berikutnya."
                        )
                        scheduler_logger.warning(self._last_error)
                    elif video_healthy is True:
                        self._camera_health[entry["url"]] = {
                            "state": "healthy",
                            "reason": None,
                        }
                        if self._last_error:
                            if self._last_error.startswith("CCTV '") and "tidak menghasilkan frame" in self._last_error:
                                self._last_error = None
                    try:
                        player_running = self.controller.is_running()
                    except Exception:
                        player_running = False
                    should_load = self._loaded_key != key or (
                        not player_running and video_healthy is not True
                    )
                    if should_load:
                        self._loaded_key = key

            try:
                if should_blank:
                    self.controller.show_blank()
                    with self._lock:
                        self._loaded_key = None
                elif entry is not None and should_load:
                    result = self.controller.load_file_and_seek(
                        entry["url"],
                        0,
                        loop=True,
                        duration=self._entry_duration,
                    )
                    if isinstance(result, dict) and result.get("error"):
                        raise RuntimeError(result["error"])
                else:
                    return None
                with self._lock:
                    if skipped_label is None:
                        self._last_error = None
                return None
            except Exception as exc:
                with self._lock:
                    self._last_error = str(exc)
                    if entry is not None:
                        self._camera_health[entry["url"]] = {
                            "state": "offline",
                            "reason": str(exc),
                        }
                scheduler_logger.exception("CCTV stream playback failed")
                return str(exc)

    def import_playlist(self, name, entries):
        with self._lock:
            self._playlists[name] = entries
            if self._active_name is None:
                self._active_name = name
                self._current_index = 0
                self._entries_played = 0
                self._entry_started_at = self._clock()
                self._entry_duration = self._dwell_seconds
                self._generation += 1
            elif self._active_name == name:
                self._current_index = 0
                self._entries_played = 0
                self._entry_started_at = self._clock()
                self._entry_duration = self._dwell_seconds
                self._generation += 1
            self._save_state()
        return self._tick()

    @staticmethod
    def _prepare_entry_data(url, label, region):
        if not isinstance(url, str):
            raise ValueError("URL CCTV wajib diisi")
        url = url.strip()
        parsed_url = _supported_stream_url(url)
        if parsed_url is None:
            raise ValueError(
                "URL CCTV harus memakai http, https, rtsp, rtmp, atau rtmps"
            )
        if len(url) > 2048:
            raise ValueError("URL CCTV maksimal 2048 karakter")
        if not isinstance(label, str) or not isinstance(region, str):
            raise ValueError("Nama CCTV dan wilayah harus berupa teks")

        label = re.sub(r"\s+", " ", label).strip()
        region = re.sub(r"\s+", " ", region).strip()
        if len(label) > 120 or len(region) > 120:
            raise ValueError("Nama CCTV dan wilayah maksimal 120 karakter")
        if not label:
            label = parsed_url.path.rstrip("/").rsplit("/", 1)[-1]
            label = label or parsed_url.hostname or url

        return {"url": url, "label": label, "region": region}

    def prepare_entry(self, url, label="", region="", playlist_name=None):
        entry = self._prepare_entry_data(url, label, region)
        with self._lock:
            playlist_name = playlist_name or self._active_name
            if playlist_name is None:
                raise ValueError("Impor playlist CCTV terlebih dahulu")
            entries = self._playlists.get(playlist_name)
            if entries is None:
                raise ValueError("Playlist CCTV tidak ditemukan")
            if any(existing["url"] == entry["url"] for existing in entries):
                raise ValueError("URL CCTV sudah ada di playlist")
        return {"playlist_name": playlist_name, "entry": entry}

    def add_entry(self, url, label="", region="", playlist_name=None):
        prepared = self.prepare_entry(url, label, region, playlist_name)
        entry = prepared["entry"]
        playlist_name = prepared["playlist_name"]
        with self._lock:
            entries = self._playlists.get(playlist_name)
            if entries is None:
                raise ValueError("Playlist CCTV tidak ditemukan")
            if any(existing["url"] == entry["url"] for existing in entries):
                raise ValueError("URL CCTV sudah ada di playlist")
            entries.append(entry)
            try:
                self._save_state()
            except OSError:
                entries.pop()
                raise
        return {
            "playlist_name": playlist_name,
            "active_playlist": self._active_name,
            "entry": entry,
        }

    def list_playlists(self):
        with self._lock:
            return {name: len(entries) for name, entries in self._playlists.items()}

    def get_playlist(self, name):
        with self._lock:
            entries = self._playlists.get(name)
            if entries is None:
                return None
            return [
                {**entry, "duration": self._dwell_seconds}
                for entry in entries
            ]

    def delete_playlist(self, name):
        with self._lock:
            if name not in self._playlists:
                return False
            del self._playlists[name]
            if self._active_name == name:
                self._active_name = None
                self._entry_started_at = None
                self._entries_played = 0
                self._generation += 1
            self._save_state()
        self._tick()
        return True

    def activate(self, name):
        with self._lock:
            if name not in self._playlists:
                return False
            self._active_name = name
            self._current_index = 0
            self._entries_played = 0
            self._entry_started_at = self._clock()
            self._entry_duration = self._dwell_seconds
            self._generation += 1
            self._save_state()
        self._tick()
        return True

    def set_dwell(self, seconds):
        if type(seconds) is not int or not MIN_DWELL_SECONDS <= seconds <= MAX_DWELL_SECONDS:
            raise ValueError(
                f"Durasi CCTV harus antara {MIN_DWELL_SECONDS} dan {MAX_DWELL_SECONDS} detik"
            )
        with self._lock:
            self._dwell_seconds = seconds
            self._save_state()
        return seconds

    def status(self):
        with self._lock:
            entries = self._playlists.get(self._active_name, [])
            active_index = self._current_index if entries else None
            current = None
            upcoming = None
            if active_index is not None:
                current = {
                    **entries[active_index],
                    "type": "live",
                    "index": active_index,
                    "elapsed": max(
                        0,
                        self._clock() - (
                            self._entry_started_at
                            if self._entry_started_at is not None
                            else self._clock()
                        ),
                    ),
                }
                if len(entries) > 1:
                    next_index = (active_index + 1) % len(entries)
                    upcoming = {
                        **entries[next_index],
                        "type": "live",
                        "index": next_index,
                    }
            camera_health = [
                {
                    "url": entry["url"],
                    "label": entry["label"],
                    "region": entry.get("region", ""),
                    **self._camera_health.get(
                        entry["url"],
                        {"state": "unknown", "reason": None},
                    ),
                }
                for entry in entries
            ]
            return {
                "active_playlist": self._active_name,
                "revision": self._generation,
                "has_schedule_today": bool(entries),
                "total_entries_today": len(entries),
                "dwell_seconds": self._dwell_seconds,
                "cycle_seconds": len(entries) * self._dwell_seconds,
                "current": current,
                "upcoming": upcoming,
                "camera_health": camera_health,
                "error": self._last_error,
            }

    def timeline(self, played_limit=5, upcoming_limit=15):
        with self._lock:
            entries = self._playlists.get(self._active_name, [])
            if not entries:
                return {"played": [], "playing": [], "upcoming": []}
            current_index = self._current_index
            played_count = min(self._entries_played, played_limit)
            played = [
                {"name": entries[(current_index - played_count + offset) % len(entries)]["label"]}
                for offset in range(played_count)
            ]
            playing = [{"name": entries[current_index]["label"], "duration_str": f"{self._dwell_seconds}s"}]
            upcoming = [
                {"name": entries[(current_index + offset) % len(entries)]["label"]}
                for offset in range(1, min(len(entries), upcoming_limit + 1))
            ]
            return {"played": played, "playing": playing, "upcoming": upcoming}

    def shutdown(self):
        self._stop_event.set()
