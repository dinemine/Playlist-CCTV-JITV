import os
import shutil
import threading
from dotenv import load_dotenv
load_dotenv()
from functools import wraps
from flask import Flask, Response, render_template, request, jsonify, session, redirect, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from mpv_controller import make_controller
from cctv_rotation import CCTVPlaylistManager, parse_xspf
from display_service import DisplayDataService

app = Flask(__name__)

# --- Config (override via environment variables, see README) ---
app.secret_key = os.environ.get("DASHBOARD_SECRET_KEY", "please-change-this-secret-key")
ADMIN_USERNAME = os.environ.get("DASHBOARD_USERNAME", "admin")
# Default password is "changeme123" — CHANGE THIS before deploying.
# Generate a real hash with: python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('yourpassword'))"
ADMIN_PASSWORD_HASH = os.environ.get(
    "DASHBOARD_PASSWORD_HASH",
    generate_password_hash("admin123"),
)

CCTV_PLAYLIST_FILE = os.path.join(os.path.dirname(__file__), "cctv_playlists.json")

# make_controller() otomatis memilih MockMPVController di Windows (dev)
# dan MPVController asli di Raspberry Pi (produksi) — tidak perlu edit manual.
mpv = make_controller()
cctv = CCTVPlaylistManager(mpv, CCTV_PLAYLIST_FILE)
display_data = DisplayDataService()
_preview_lock = threading.Lock()
_preview_stop_event = None

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if username == ADMIN_USERNAME and check_password_hash(ADMIN_PASSWORD_HASH, password):
            session["logged_in"] = True
            return redirect(url_for("dashboard"))
        error = "Username atau password salah"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html")


@app.route("/cctv")
def public_cctv_display():
    return render_template("alias_display.html")


@app.route("/cuaca")
def public_weather_display():
    return render_template("weather_display.html")


@app.route("/monitor")
def public_combined_display():
    return render_template("public_display.html")


@app.route("/api/display/status")
def api_display_status():
    status = cctv.status()
    current = status["current"]
    if current:
        current = {
            "label": current["label"],
            "region": current.get("region", ""),
            "index": current["index"],
        }
    return jsonify({
        "current": current,
        "revision": status["revision"],
        "active": status["has_schedule_today"],
        "total_entries": status["total_entries_today"],
    })


@app.route("/api/display/weather")
def api_display_weather():
    status = cctv.status()
    data = display_data.get_display_data(status["current"])
    return jsonify({**data, "revision": status["revision"]})


@app.route("/api/display/camera")
def api_display_camera():
    status = cctv.status()
    camera_data = display_data.get_camera_data(status["current"])
    current = camera_data["current"]
    if current:
        current = {
            key: current[key]
            for key in ("label", "source_label", "region", "index")
        }
    return jsonify({
        **camera_data,
        "current": current,
        "revision": status["revision"],
    })


@app.route("/api/import-xspf", methods=["POST"])
@login_required
def api_import_xspf():
    uploads = request.files.getlist("file")
    if not uploads:
        return jsonify({"error": "Pilih setidaknya satu file .xspf"}), 400

    results = []
    errors = []
    for uploaded in uploads:
        filename = uploaded.filename or ""
        if not filename.lower().endswith(".xspf"):
            errors.append(f"{filename or 'File'}: hanya format .xspf yang didukung")
            continue
        try:
            playlist = parse_xspf(uploaded.read(), filename)
            playback_error = cctv.import_playlist(playlist["name"], playlist["entries"])
        except (OSError, ValueError) as exc:
            errors.append(f"{filename}: {exc}")
            continue

        results.append({
            "name": playlist["name"],
            "track_count": len(playlist["entries"]),
            "skipped_count": playlist["skipped_count"],
            "playback_error": playback_error,
        })

    if not results:
        return jsonify({"error": "; ".join(errors)}), 400
    return jsonify({"results": results, "errors": errors})

@app.route("/api/status")
@login_required
def api_status():
    data = mpv.status()
    cctv_status = cctv.status()
    data["cctv_timeline"] = cctv.timeline()
    current = cctv_status["current"]
    data["running"] = bool(current and data.get("running"))
    if current:
        data["current_file"] = current["label"]
        data["playlist_index"] = current["index"]
        data["playlist_count"] = cctv_status["total_entries_today"]
        data["current_time_pos"] = current["elapsed"]
        data["current_duration_sec"] = cctv_status["dwell_seconds"]
    return jsonify(data)


# ---------- CCTV playlists ----------

@app.route("/api/named-playlists", methods=["GET"])
@login_required
def api_list_named_playlists():
    return jsonify(cctv.list_playlists())


@app.route("/api/named-playlists/<name>", methods=["DELETE"])
@login_required
def api_delete_named_playlist(name):
    if not cctv.delete_playlist(name):
        return jsonify({"error": "Playlist CCTV tidak ditemukan"}), 404
    return jsonify({"status": "ok"})


@app.route("/api/cctv/status")
@login_required
def api_cctv_status():
    return jsonify(cctv.status())


def _cctv_preview_response():
    global _preview_stop_event
    if shutil.which("ffmpeg") is None:
        return jsonify({"error": "FFmpeg diperlukan untuk menampilkan preview CCTV"}), 503
    stop_event = threading.Event()
    with _preview_lock:
        if _preview_stop_event is not None:
            _preview_stop_event.set()
        _preview_stop_event = stop_event

    def release_preview():
        global _preview_stop_event
        with _preview_lock:
            if _preview_stop_event is stop_event:
                _preview_stop_event = None

    def frames():
        preview = None
        try:
            preview = cctv.preview_frames(stop_event)
            for frame in preview:
                yield (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(frame)).encode("ascii")
                    + b"\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
        finally:
            try:
                if preview is not None:
                    preview.close()
            finally:
                release_preview()

    response = Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Accel-Buffering"] = "no"
    response.call_on_close(release_preview)
    return response


@app.route("/api/cctv/preview.mjpg")
@login_required
def api_cctv_preview():
    return _cctv_preview_response()


@app.route("/api/display/preview.mjpg")
def api_public_cctv_preview():
    return _cctv_preview_response()


@app.route("/api/cctv/activate", methods=["POST"])
@login_required
def api_cctv_activate():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Permintaan aktivasi tidak valid"}), 400
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        return jsonify({"error": "Pilih playlist CCTV yang akan diaktifkan"}), 400
    if not cctv.activate(name):
        return jsonify({"error": "Playlist CCTV tidak ditemukan"}), 404
    return jsonify({"status": "ok", "active_playlist": name})


@app.route("/api/cctv/entries", methods=["POST"])
@login_required
def api_cctv_add_entry():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Data URL CCTV tidak valid"}), 400
    try:
        prepared = cctv.prepare_entry(
            payload.get("url"),
            payload.get("alias", ""),
            payload.get("region", ""),
            payload.get("playlist_name"),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    camera = {
        "url": payload.get("url"),
        "title": payload.get("title"),
        "alias": payload.get("alias"),
        "region": payload.get("region"),
        "adm4": payload.get("adm4"),
        "lat": payload.get("lat"),
        "lon": payload.get("lon"),
    }
    try:
        registration = display_data.register_camera(camera)
        registered_camera = registration["camera"]
        result = cctv.add_entry(
            registered_camera["url"],
            registered_camera["alias"],
            registered_camera["region"],
            playlist_name=prepared["playlist_name"],
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        app.logger.warning("Pendaftaran kamera gagal diverifikasi: %s", exc)
        return jsonify({"error": str(exc)}), 502
    except OSError:
        app.logger.exception("Tidak dapat menyimpan URL CCTV ke playlist")
        return jsonify({
            "error": (
                "Kamera sudah terdaftar, tetapi gagal disimpan ke playlist. "
                "Coba kirim ulang untuk menautkannya."
            )
        }), 500
    return jsonify({
        "status": "ok",
        "camera_created": registration["created"],
        **result,
    })


@app.route("/api/cctv/playlists/<name>")
@login_required
def api_cctv_playlist_detail(name):
    entries = cctv.get_playlist(name)
    if entries is None:
        return jsonify({"error": "Playlist CCTV tidak ditemukan"}), 404
    return jsonify(entries)


@app.route("/api/cctv/dwell", methods=["POST"])
@login_required
def api_cctv_set_dwell():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Permintaan durasi tidak valid"}), 400
    seconds = payload.get("seconds")
    try:
        saved = cctv.set_dwell(seconds)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"status": "ok", "dwell_seconds": saved})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
