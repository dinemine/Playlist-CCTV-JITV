let timerBaseline = { elapsedSec: null, durationSec: null, atMs: null, paused: true };
let cctvPreviewUrl = null;
let rundownPlaylistName = null;

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  return res.json();
}

function esc(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function formatSeconds(seconds) {
  if (seconds == null) return "--:--";
  seconds = Math.floor(seconds);
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const mm = h ? String(m).padStart(2, "0") : m;
  const ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function renderQueueList(elementId, items, emptyLabel) {
  const ul = document.getElementById(elementId);
  ul.innerHTML = "";
  if (items.length === 0) {
    ul.innerHTML = `<li class="queue-empty">${emptyLabel}</li>`;
    return;
  }
  items.forEach((item) => {
    const li = document.createElement("li");
    li.textContent = item.duration_str ? `${item.name} (${item.duration_str})` : item.name;
    ul.appendChild(li);
  });
}

function renderNowPlayingTimer(status) {
  const el = document.getElementById("now-playing-timer");
  if (!status.running || status.current_time_pos == null) {
    el.innerHTML = "";
    timerBaseline = { elapsedSec: null, durationSec: null, atMs: null, paused: true };
    return;
  }

  timerBaseline = {
    elapsedSec: status.current_time_pos || 0,
    durationSec: status.current_duration_sec || 0,
    atMs: Date.now(),
    paused: !!status.paused,
  };

  if (el.children.length === 0) {
    const bar = document.createElement("div");
    bar.className = "timer-bar";
    bar.innerHTML = '<div class="timer-bar-fill"></div>';
    const label = document.createElement("div");
    label.className = "timer-label";
    el.append(bar, label);
  }
  tickTimerDisplay();
}

function updateCCTVPreview(current) {
  const image = document.getElementById("cctv-preview");
  const message = document.getElementById("cctv-preview-message");
  const label = document.getElementById("cctv-preview-label");
  if (!current) {
    image.removeAttribute("src");
    cctvPreviewUrl = null;
    image.hidden = true;
    message.hidden = false;
    message.textContent = "Belum ada CCTV yang sedang ditayangkan.";
    label.textContent = "Belum ada CCTV aktif";
    return;
  }

  label.textContent = `${current.label}${current.region ? ` (${current.region})` : ""}`;
  if (current.url === cctvPreviewUrl) return;

  cctvPreviewUrl = current.url;
  image.onerror = () => {
    if (cctvPreviewUrl !== current.url) return;
    image.hidden = true;
    message.hidden = false;
    message.textContent = "Preview tidak tersedia. Periksa player dan koneksi FFmpeg ke stream.";
  };
  image.onload = () => {
    if (cctvPreviewUrl === current.url) message.hidden = true;
  };
  image.hidden = false;
  message.hidden = false;
  message.textContent = "Menghubungkan preview CCTV...";
  image.src = `/api/cctv/preview.mjpg?revision=${Date.now()}`;
}

function tickTimerDisplay() {
  const el = document.getElementById("now-playing-timer");
  if (!el || timerBaseline.atMs == null) return;

  const fill = el.querySelector(".timer-bar-fill");
  const label = el.querySelector(".timer-label");
  if (!fill || !label) return;

  let elapsedSec = timerBaseline.elapsedSec;
  if (!timerBaseline.paused) elapsedSec += (Date.now() - timerBaseline.atMs) / 1000;
  const totalSec = timerBaseline.durationSec || 0;
  elapsedSec = Math.min(elapsedSec, totalSec || elapsedSec);
  fill.style.width = (totalSec > 0 ? Math.min(100, (elapsedSec / totalSec) * 100) : 0) + "%";
  label.textContent = `${formatSeconds(elapsedSec)} / ${formatSeconds(totalSec)}`;
}

async function pollStatus() {
  const status = await api("/api/status");
  const dot = document.getElementById("status-dot");
  const text = document.getElementById("status-text");
  if (!status.running) {
    dot.classList.remove("on");
    text.textContent = "Belum ada stream CCTV yang aktif";
    renderQueueList("queue-played", [], "Belum ada CCTV yang diputar");
    renderQueueList("queue-playing", [], "Tidak ada CCTV yang sedang diputar");
    renderQueueList("queue-upcoming", [], "Belum ada CCTV berikutnya");
    document.getElementById("now-playing-timer").innerHTML = "";
    return;
  }

  dot.classList.add("on");
  const state = status.paused ? "Paused" : "Playing";
  text.textContent = `${state} — ${status.current_file || "-"}`;
  const timeline = status.cctv_timeline || { played: [], playing: [], upcoming: [] };
  renderQueueList("queue-played", timeline.played, "Belum ada CCTV yang diputar");
  renderQueueList("queue-playing", timeline.playing, "Tidak ada CCTV yang sedang diputar");
  renderQueueList("queue-upcoming", timeline.upcoming, "Belum ada CCTV berikutnya");
  renderNowPlayingTimer(status);
}

async function loadNamedPlaylists() {
  const [playlists, status] = await Promise.all([
    api("/api/named-playlists"),
    api("/api/cctv/status"),
  ]);
  const ul = document.getElementById("named-playlist-list");
  ul.innerHTML = "";
  const names = Object.keys(playlists);
  if (names.length === 0) {
    ul.innerHTML = "<li>Belum ada playlist CCTV tersimpan</li>";
    return;
  }

  names.forEach((name) => {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.className = "file-name";
    span.textContent = `${name === status.active_playlist ? "▶ " : ""}${name} (${playlists[name]} CCTV)${name === status.active_playlist ? " — AKTIF" : ""}`;
    const btnGroup = document.createElement("div");
    btnGroup.className = "btn-group";

    if (name !== status.active_playlist) {
      const activateButton = document.createElement("button");
      activateButton.textContent = "Aktifkan";
      activateButton.onclick = async () => {
        const result = await api("/api/cctv/activate", {
          method: "POST",
          body: JSON.stringify({ name }),
        });
        if (result.error) {
          alert(result.error);
          return;
        }
        loadNamedPlaylists();
        loadCCTVStatus();
      };
      btnGroup.appendChild(activateButton);
    }

    const rundownButton = document.createElement("button");
    rundownButton.textContent = "👁 Daftar";
    rundownButton.title = "Lihat daftar CCTV di playlist ini";
    rundownButton.onclick = () => openRundown(name);

    const deleteButton = document.createElement("button");
    deleteButton.textContent = "Hapus";
    deleteButton.onclick = async () => {
      if (!confirm(`Hapus playlist "${name}"?`)) return;
      const result = await api(`/api/named-playlists/${encodeURIComponent(name)}`, { method: "DELETE" });
      if (result.error) {
        alert(result.error);
        return;
      }
      loadNamedPlaylists();
      loadCCTVStatus();
    };

    btnGroup.append(rundownButton, deleteButton);
    li.append(span, btnGroup);
    ul.appendChild(li);
  });
}

async function openRundown(name) {
  rundownPlaylistName = name;
  const modal = document.getElementById("rundown-modal");
  const title = document.getElementById("rundown-title");
  const summary = document.getElementById("rundown-summary");
  const tbody = document.getElementById("rundown-tbody");

  title.textContent = `Daftar CCTV: ${name}`;
  summary.textContent = "Memuat...";
  tbody.innerHTML = "";
  modal.classList.add("open");

  const [res, status] = await Promise.all([
    fetch(`/api/cctv/playlists/${encodeURIComponent(name)}`),
    api("/api/cctv/status"),
  ]);
  const entries = await res.json();
  if (!res.ok) {
    summary.textContent = entries.error || "Gagal memuat daftar CCTV.";
    return;
  }

  const totalSec = entries.reduce((sum, entry) => sum + (entry.duration || 0), 0);
  summary.innerHTML =
    `<span>📡 ${entries.length} CCTV</span>` +
    `<span>⏱ Satu putaran: ${formatSeconds(totalSec)}</span>` +
    `<span>Tampil ${formatSeconds(entries[0] ? entries[0].duration : 0)} per CCTV</span>`;

  const healthByUrl = new Map(
    (status.active_playlist === name ? status.camera_health || [] : [])
      .map((camera) => [camera.url, camera]),
  );
  entries.forEach((entry, index) => {
    const tr = document.createElement("tr");
    tr.className = "row-live";
    const health = healthByUrl.get(entry.url);
    const healthState = health ? health.state : "unknown";
    const healthLabel = healthState === "offline"
      ? "Mati"
      : healthState === "healthy" ? "Sehat" : "Belum diuji";
    const healthBadge = healthState === "offline"
      ? "badge-offline"
      : healthState === "healthy" ? "badge-healthy" : "badge-unknown";
    tr.innerHTML =
      `<td class="col-time">${index + 1}</td>` +
      `<td class="col-label" title="${esc(entry.url)}">${esc(entry.label || "-")}</td>` +
      `<td class="col-dur">${esc(entry.region || "-")}</td>` +
      '<td class="col-status"><span class="badge badge-live">📡 Playlist</span></td>' +
      `<td class="col-health"><span class="badge ${healthBadge}" title="${esc(health && health.reason || "")}">${healthLabel}</span></td>`;
    tbody.appendChild(tr);
  });
}

function closeRundown() {
  document.getElementById("rundown-modal").classList.remove("open");
}

document.getElementById("btn-close-rundown").onclick = closeRundown;
document.getElementById("rundown-modal").addEventListener("click", (event) => {
  if (event.target === document.getElementById("rundown-modal")) closeRundown();
});

document.getElementById("manual-cctv-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = document.getElementById("btn-add-cctv-url");
  const note = document.getElementById("manual-cctv-note");
  if (!rundownPlaylistName) {
    note.textContent = "Pilih playlist CCTV terlebih dahulu.";
    note.className = "chunk-size-saved-note error";
    return;
  }
  button.disabled = true;
  note.textContent = "Menambahkan CCTV...";
  note.className = "chunk-size-saved-note";

  try {
    const result = await api("/api/cctv/entries", {
      method: "POST",
      body: JSON.stringify({
        url: document.getElementById("manual-cctv-url").value,
        title: document.getElementById("manual-cctv-title").value,
        alias: document.getElementById("manual-cctv-alias").value,
        region: document.getElementById("manual-cctv-region").value,
        adm4: document.getElementById("manual-cctv-adm4").value,
        lat: document.getElementById("manual-cctv-lat").value,
        lon: document.getElementById("manual-cctv-lon").value,
        playlist_name: rundownPlaylistName,
      }),
    });
    if (result.error) {
      note.textContent = result.error;
      note.className = "chunk-size-saved-note error";
      return;
    }

    form.reset();
    note.textContent =
      `"${result.entry.label}" ditambahkan ke playlist "${result.playlist_name}" dan ` +
      (result.camera_created
        ? "didaftarkan di daftar_kamera."
        : "sudah tertaut ke daftar_kamera.");
    note.className = "chunk-size-saved-note ok";
    await Promise.all([
      loadNamedPlaylists(),
      loadCCTVStatus(),
      openRundown(result.playlist_name),
    ]);
  } catch (error) {
    note.textContent = "Gagal menambahkan CCTV. Periksa koneksi lalu coba lagi.";
    note.className = "chunk-size-saved-note error";
    console.error("Gagal menambahkan URL CCTV:", error);
  } finally {
    button.disabled = false;
  }
});

document.getElementById("btn-import-xspf").onclick = async () => {
  const input = document.getElementById("import-xspf-input");
  const note = document.getElementById("import-xspf-note");
  if (!input.files || input.files.length === 0) {
    note.textContent = "Pilih file .xspf dulu";
    note.className = "chunk-size-saved-note error";
    return;
  }

  const formData = new FormData();
  for (const file of input.files) formData.append("file", file);
  note.textContent = "Memproses file, mohon tunggu...";
  note.className = "chunk-size-saved-note";

  const res = await fetch("/api/import-xspf", { method: "POST", body: formData });
  const data = await res.json();
  if (!res.ok || data.error) {
    note.textContent = data.error || "Impor XSPF gagal.";
    note.className = "chunk-size-saved-note error";
    return;
  }

  input.value = "";
  const totalTracks = data.results.reduce((sum, result) => sum + result.track_count, 0);
  const totalSkipped = data.results.reduce((sum, result) => sum + result.skipped_count, 0);
  let summary = `${data.results.length} playlist CCTV diimpor (${totalTracks} stream total)`;
  if (totalSkipped > 0) summary += `, ${totalSkipped} track dilewati (duplikat/URL tidak didukung)`;
  if (data.errors.length > 0) summary += ` | Gagal: ${data.errors.join("; ")}`;
  const playbackErrors = data.results
    .filter((result) => result.playback_error)
    .map((result) => `${result.name}: ${result.playback_error}`);
  if (playbackErrors.length > 0) summary += ` | Player: ${playbackErrors.join("; ")}`;
  note.textContent = summary;
  note.className = data.errors.length > 0 || playbackErrors.length > 0
    ? "chunk-size-saved-note error" : "chunk-size-saved-note ok";
  loadNamedPlaylists();
  loadCCTVStatus();
};

async function loadCCTVStatus() {
  const status = await api("/api/cctv/status");
  const text = document.getElementById("cctv-status-text");
  const detail = document.getElementById("cctv-detail");
  const dot = document.getElementById("precision-dot");
  const dwellInput = document.getElementById("dwell-input");
  dot.classList.toggle("on", !!status.has_schedule_today);
  if (document.activeElement !== dwellInput && status.dwell_seconds) {
    dwellInput.value = status.dwell_seconds;
  }

  if (!status.has_schedule_today) {
    text.textContent = "Belum ada playlist CCTV aktif. Impor file .xspf atau aktifkan playlist.";
    detail.innerHTML = status.error ? `<div class="error">${esc(status.error)}</div>` : "";
    updateCCTVPreview(null);
    return;
  }

  updateCCTVPreview(status.current);
  text.textContent =
    `Rotasi CCTV — playlist "${status.active_playlist}" (${status.total_entries_today} CCTV, ${formatSeconds(status.cycle_seconds)} per putaran)`;
  let html = "";
  if (status.current) {
    html += `<div><strong>Sekarang:</strong> ${esc(status.current.label)}${status.current.region ? ` (${esc(status.current.region)})` : ""} — CCTV ${status.current.index + 1}/${status.total_entries_today}</div>`;
  }
  if (status.upcoming) {
    html += `<div><strong>Berikutnya:</strong> ${esc(status.upcoming.label)}</div>`;
  }
  const failedCameras = (status.camera_health || [])
    .filter((camera) => camera.state === "offline")
    .map((camera) => camera.label);
  if (failedCameras.length > 0) {
    html += `<div class="error"><strong>CCTV mati:</strong> ${failedCameras.map(esc).join(", ")}</div>`;
  }
  if (status.error) {
    html += `<div class="error"><strong>Gangguan player:</strong> ${esc(status.error)}</div>`;
  }
  detail.innerHTML = html;
}

document.getElementById("btn-save-dwell").onclick = async () => {
  const note = document.getElementById("dwell-note");
  const seconds = Number.parseInt(document.getElementById("dwell-input").value, 10);
  const result = await api("/api/cctv/dwell", {
    method: "POST",
    body: JSON.stringify({ seconds }),
  });
  if (result.error) {
    note.textContent = result.error;
    note.className = "chunk-size-saved-note error";
  } else {
    note.textContent = `Tersimpan: ${result.dwell_seconds} detik (berlaku di pergantian berikutnya)`;
    note.className = "chunk-size-saved-note ok";
  }
};

setInterval(tickTimerDisplay, 1000);
loadNamedPlaylists();
loadCCTVStatus();
pollStatus();
setInterval(pollStatus, 3000);
setInterval(loadCCTVStatus, 3000);

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeRundown();
});
