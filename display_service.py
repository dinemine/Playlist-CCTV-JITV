import json
import logging
import math
import os
import re
import time
import urllib.parse
import urllib.request


logger = logging.getLogger(__name__)

CAMERA_DIRECTORY_URL = os.environ.get(
    "CCTV_CAMERA_DIRECTORY_URL",
    "http://202.169.232.241:8030/daftar_kamera",
)
CAMERA_CREATE_URL = os.environ.get(
    "CCTV_CAMERA_CREATE_URL",
    "http://202.169.232.241:8030/kamera/tambah",
)
BMKG_FORECAST_URL = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
CAMERA_CACHE_SECONDS = 300
WEATHER_CACHE_SECONDS = 600
REQUEST_TIMEOUT_SECONDS = 8


def _normalized_key(value):
    value = str(value or "").strip()
    if not value:
        return ""
    parsed = urllib.parse.urlsplit(value)
    name = parsed.path.rsplit("/", 1)[-1] if parsed.scheme else value.rsplit("/", 1)[-1]
    name = re.sub(r"^mp4:", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\.(stream|m3u8|mp4)$", "", name, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _canonical_camera_url(value):
    parsed = urllib.parse.urlsplit(str(value or "").strip())
    return (
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path.rstrip("/"),
        parsed.query,
    )


def _camera_keys(camera):
    values = (camera.get("url"), camera.get("title"), camera.get("alias"), camera.get("alias_name"))
    keys = set()
    for value in values:
        key = _normalized_key(value)
        if key:
            keys.add(key)
    return keys


def _first_value(item, *keys):
    for key in keys:
        value = item.get(key)
        if value is not None and value != "":
            return value
    return None


def _parse_forecast(payload):
    if not isinstance(payload, dict):
        raise ValueError("Format prakiraan BMKG tidak valid")
    blocks = payload.get("data")
    if not isinstance(blocks, list):
        raise ValueError("Format prakiraan BMKG tidak valid")

    forecasts = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        weather_groups = block.get("cuaca", [])
        if not isinstance(weather_groups, list):
            continue
        for group in weather_groups:
            if isinstance(group, list):
                forecasts.extend(item for item in group if isinstance(item, dict))
            elif isinstance(group, dict):
                forecasts.append(group)

    if not forecasts:
        raise ValueError("Data prakiraan BMKG kosong")

    item = forecasts[0]
    weather = _first_value(item, "weather_desc", "weatherDesc")
    if weather is None:
        weather_code = item.get("weather")
        weather = str(weather_code) if weather_code is not None else "Cuaca tidak tersedia"
    else:
        weather_code = item.get("weather")

    location = payload.get("lokasi")
    if not isinstance(location, dict):
        location = {}

    return {
        "temperature": _first_value(item, "t", "temperature", "tempC"),
        "description": str(weather),
        "weather_code": weather_code,
        "wind_speed": _first_value(item, "ws", "windSpeedKmh"),
        "humidity": _first_value(item, "hu", "humidity"),
        "forecast_time": _first_value(item, "local_datetime", "datetime"),
        "area": _first_value(location, "desa", "desa_kelurahan", "kecamatan"),
    }


class DisplayDataService:
    def __init__(
        self,
        camera_directory_url=CAMERA_DIRECTORY_URL,
        camera_cache_seconds=CAMERA_CACHE_SECONDS,
        weather_cache_seconds=WEATHER_CACHE_SECONDS,
        clock=time.monotonic,
        camera_create_url=CAMERA_CREATE_URL,
    ):
        self.camera_directory_url = camera_directory_url
        self.camera_create_url = camera_create_url
        self.camera_cache_seconds = camera_cache_seconds
        self.weather_cache_seconds = weather_cache_seconds
        self._clock = clock
        self._camera_records = None
        self._camera_expiry = 0
        self._weather_cache = {}

    @staticmethod
    def _fetch_json(url):
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "JITV-CCTV-Dashboard"},
        )
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))

    @staticmethod
    def _parse_camera_records(payload):
        records = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            raise ValueError("Format daftar kamera tidak valid")
        return [record for record in records if isinstance(record, dict)]

    def _get_camera_records(self, force_refresh=False):
        if (
            not force_refresh
            and self._camera_records is not None
            and self._clock() < self._camera_expiry
        ):
            return self._camera_records

        self._camera_records = self._parse_camera_records(
            self._fetch_json(self.camera_directory_url)
        )
        self._camera_expiry = self._clock() + self.camera_cache_seconds
        return self._camera_records

    @staticmethod
    def _validate_camera_record(camera):
        if not isinstance(camera, dict):
            raise ValueError("Data kamera tidak valid")
        clean = {}
        for key in ("url", "title", "alias", "region", "adm4"):
            value = camera.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{key} wajib diisi")
            clean[key] = re.sub(r"\s+", " ", value).strip()

        parsed_url = urllib.parse.urlsplit(clean["url"])
        if parsed_url.scheme.lower() not in {"http", "https", "rtsp", "rtmp", "rtmps"}:
            raise ValueError("URL CCTV memakai skema yang tidak didukung")
        if not parsed_url.netloc:
            raise ValueError("URL CCTV tidak valid")
        if len(clean["url"]) > 2048:
            raise ValueError("URL CCTV maksimal 2048 karakter")
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{2}\.\d{4}", clean["adm4"]):
            raise ValueError("Kode ADM4 harus berformat 00.00.00.0000")
        if any(len(clean[key]) > 120 for key in ("title", "alias", "region")):
            raise ValueError("Nama, alias, dan wilayah maksimal 120 karakter")

        coordinates = {}
        for key, lower, upper in (("lat", -90, 90), ("lon", -180, 180)):
            value = camera.get(key)
            if value is None or value == "":
                coordinates[key] = None
                continue
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} harus berupa angka") from exc
            if not math.isfinite(number) or not lower <= number <= upper:
                raise ValueError(f"{key} di luar rentang yang valid")
            coordinates[key] = number
        if (coordinates["lat"] is None) != (coordinates["lon"] is None):
            raise ValueError("Latitude dan longitude harus diisi berpasangan")
        return {**clean, **coordinates}

    @staticmethod
    def _camera_record_matches_url(record, url):
        return _canonical_camera_url(record.get("url")) == _canonical_camera_url(url)

    @staticmethod
    def _directory_camera_fields(record):
        return {
            "url": _first_value(record, "url") or "",
            "title": _first_value(record, "title", "name") or "",
            "alias": _first_value(record, "alias", "alias_name") or "",
            "region": _first_value(record, "region") or "",
            "adm4": _first_value(record, "adm4", "ADM4") or "",
            "lat": record.get("lat"),
            "lon": record.get("lon"),
            "enabled": record.get("enabled", True),
        }

    def register_camera(self, camera):
        camera = self._validate_camera_record(camera)
        try:
            records = self._get_camera_records(force_refresh=True)
        except (OSError, ValueError) as exc:
            raise RuntimeError("Tidak dapat membaca daftar kamera dari layanan") from exc
        existing = next(
            (
                record for record in records
                if self._camera_record_matches_url(record, camera["url"])
            ),
            None,
        )
        if existing:
            existing = self._directory_camera_fields(existing)
            if existing["enabled"] is False:
                raise ValueError("URL CCTV sudah terdaftar tetapi sedang nonaktif")
            if any(
                existing[key] != camera[key]
                for key in ("title", "alias", "region", "adm4")
            ):
                raise ValueError(
                    "URL CCTV sudah terdaftar dengan data berbeda. "
                    "Perbarui datanya di halaman Kelola Kamera terlebih dahulu."
                )
            return {"camera": existing, "created": False}

        form_data = {
            "name": camera["title"],
            "alias": camera["alias"],
            "region": camera["region"],
            "lat": "" if camera["lat"] is None else str(camera["lat"]),
            "lon": "" if camera["lon"] is None else str(camera["lon"]),
            "adm4": camera["adm4"],
            "url": camera["url"],
        }
        request = urllib.request.Request(
            self.camera_create_url,
            data=urllib.parse.urlencode(form_data).encode("utf-8"),
            headers={
                "Accept": "text/html",
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "JITV-CCTV-Dashboard",
            },
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=REQUEST_TIMEOUT_SECONDS,
            ) as response:
                response.read()
            records = self._parse_camera_records(
                self._fetch_json(self.camera_directory_url)
            )
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                "Tidak dapat mendaftarkan atau memverifikasi kamera di layanan"
            ) from exc
        registered = next(
            (
                record for record in records
                if self._camera_record_matches_url(record, camera["url"])
            ),
            None,
        )
        if not registered:
            raise RuntimeError(
                "Layanan Kelola Kamera belum menampilkan URL baru di daftar_kamera"
            )
        registered = self._directory_camera_fields(registered)
        if any(
            registered[key] != camera[key]
            for key in ("title", "alias", "region", "adm4")
        ):
            raise RuntimeError(
                "URL sudah masuk daftar_kamera, tetapi data alias, wilayah, atau ADM4 berbeda"
            )
        if registered["enabled"] is False:
            raise RuntimeError("URL masuk daftar_kamera tetapi statusnya nonaktif")

        self._camera_records = records
        self._camera_expiry = self._clock() + self.camera_cache_seconds
        return {"camera": registered, "created": True}

    def _get_camera(self, current, records):
        keys = {
            _normalized_key(current.get("url")),
            _normalized_key(current.get("label")),
        }
        keys.discard("")
        for record in records:
            if record.get("enabled") is False:
                continue
            if keys.intersection(_camera_keys(record)):
                return record
        return None

    def _get_weather(self, adm4):
        cached = self._weather_cache.get(adm4)
        if cached and self._clock() < cached[0]:
            return cached[1]

        url = f"{BMKG_FORECAST_URL}?{urllib.parse.urlencode({'adm4': adm4})}"
        weather = _parse_forecast(self._fetch_json(url))
        self._weather_cache[adm4] = (
            self._clock() + self.weather_cache_seconds,
            weather,
        )
        return weather

    def get_camera_data(self, current):
        if not current:
            return {"current": None, "error": None}

        errors = []
        try:
            records = self._get_camera_records()
        except (OSError, ValueError):
            logger.warning("Tidak dapat memuat daftar alias CCTV")
            records = self._camera_records or []
            errors.append("Daftar alias CCTV sementara tidak dapat diperbarui.")

        camera = self._get_camera(current, records)
        label = current.get("label") or "CCTV tidak diketahui"
        adm4 = None
        if camera:
            label = _first_value(camera, "alias", "alias_name") or label
            adm4 = _first_value(camera, "adm4", "ADM4")
        else:
            errors.append("Alias dan kode wilayah kamera belum ditemukan.")

        current_data = {
            "label": label,
            "source_label": current.get("label") or "",
            "region": current.get("region", ""),
            "index": current.get("index"),
            "adm4": adm4,
        }
        return {
            "current": current_data,
            "error": " ".join(errors) or None,
        }

    def get_display_data(self, current):
        camera_data = self.get_camera_data(current)
        current_data = camera_data["current"]
        if not current_data:
            return {**camera_data, "weather": None}

        errors = [camera_data["error"]] if camera_data["error"] else []
        weather = None
        adm4 = current_data["adm4"]
        if adm4:
            try:
                weather = self._get_weather(str(adm4))
            except (OSError, ValueError):
                logger.warning("Tidak dapat memuat prakiraan BMKG untuk kamera aktif")
                errors.append("Prakiraan cuaca BMKG belum dapat dimuat.")

        public_current = {
            key: value for key, value in current_data.items() if key != "adm4"
        }
        return {
            "current": public_current,
            "weather": weather,
            "error": " ".join(errors) or None,
        }
