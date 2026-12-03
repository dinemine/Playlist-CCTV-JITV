const displayElements = {
  video: document.getElementById("display-video"),
  videoMessage: document.getElementById("video-message"),
  cameraName: document.getElementById("camera-name"),
  cameraRegion: document.getElementById("camera-region"),
  cameraCounter: document.getElementById("camera-counter"),
  weatherArea: document.getElementById("weather-area"),
  temperature: document.getElementById("weather-temperature"),
  weatherIcon: document.getElementById("weather-icon"),
  description: document.getElementById("weather-description"),
  wind: document.getElementById("weather-wind"),
  humidity: document.getElementById("weather-humidity"),
  error: document.getElementById("weather-error"),
};

let activeCameraKey = null;
let activeRevision = null;
let aliasCameraKey = null;
let aliasCameraLabel = null;
let weatherRefreshAt = 0;
let weatherRequestInFlight = false;
let previewRetryTimer = null;
let displayActive = false;

function getCameraKey(current) {
  if (!current) return null;
  return `${current.index}:${current.source_label || current.label}:${current.region || ""}`;
}

function weatherIcon(code) {
  const numericCode = Number(code);
  if ([5, 10, 45].includes(numericCode)) return "🌫️";
  if ((numericCode >= 60 && numericCode <= 64) ||
      (numericCode >= 80 && numericCode <= 82) ||
      (numericCode >= 85 && numericCode <= 86)) return "🌧️";
  if ([95, 97].includes(numericCode)) return "⛈️";
  if ([1, 2, 3].includes(numericCode)) return "🌤️";
  if (numericCode === 0) return "☀️";
  if (numericCode === 4) return "☁️";
  return "⛅";
}

function renderWeather(weather) {
  if (!weather) {
    displayElements.weatherArea.textContent = "Prakiraan mengikuti lokasi CCTV aktif";
    displayElements.temperature.textContent = "--°";
    displayElements.weatherIcon.textContent = "⛅";
    displayElements.description.textContent = "Memuat prakiraan cuaca BMKG...";
    displayElements.wind.textContent = "--";
    displayElements.humidity.textContent = "--";
    return;
  }

  displayElements.weatherArea.textContent = weather.area || "Wilayah kamera aktif";
  displayElements.temperature.textContent =
    weather.temperature == null ? "--°" : `${weather.temperature}°`;
  displayElements.weatherIcon.textContent = weatherIcon(weather.weather_code);
  displayElements.description.textContent = weather.description || "Cuaca tidak tersedia";
  displayElements.wind.textContent =
    weather.wind_speed == null ? "--" : `${weather.wind_speed} km/jam`;
  displayElements.humidity.textContent =
    weather.humidity == null ? "--" : `${weather.humidity}%`;
}

function renderDisplay(data) {
  const current = data.current;
  if (!current) {
    displayActive = false;
    activeCameraKey = null;
    activeRevision = data.revision;
    aliasCameraKey = null;
    aliasCameraLabel = null;
    if (previewRetryTimer) window.clearTimeout(previewRetryTimer);
    previewRetryTimer = null;
    displayElements.cameraName.textContent = "Belum ada CCTV aktif";
    displayElements.cameraRegion.textContent = "Aktifkan playlist dari dashboard operator";
    displayElements.cameraCounter.textContent = "-- / --";
    displayElements.video.removeAttribute("src");
    displayElements.video.hidden = true;
    displayElements.videoMessage.hidden = false;
    displayElements.videoMessage.textContent = "Menunggu playlist CCTV aktif...";
    renderWeather(null);
    displayElements.error.hidden = true;
    displayElements.error.textContent = "";
    return;
  }

  const key = getCameraKey(current);
  const cameraChanged = key !== activeCameraKey || data.revision !== activeRevision;
  displayActive = true;
  activeCameraKey = key;
  activeRevision = data.revision;
  if (cameraChanged) {
    aliasCameraKey = null;
    aliasCameraLabel = null;
  }
  displayElements.cameraName.textContent =
    aliasCameraKey === key ? aliasCameraLabel : current.label;
  displayElements.cameraRegion.textContent = current.region || "Lokasi kamera";
  displayElements.cameraCounter.textContent =
    current.index == null ? "LIVE" : `${current.index + 1} / ${data.total_entries}`;
  if (!displayElements.video.getAttribute("src") || cameraChanged) {
    connectPreview(data.revision);
  }
  displayElements.video.hidden = false;
  displayElements.videoMessage.hidden = true;
  if (cameraChanged) {
    weatherRefreshAt = 0;
    renderWeather(null);
  }
  if (!weatherRequestInFlight && Date.now() >= weatherRefreshAt) {
    updateWeather(key, data.revision);
  }
}

function connectPreview(revision) {
  if (previewRetryTimer) window.clearTimeout(previewRetryTimer);
  previewRetryTimer = null;
  displayElements.video.hidden = true;
  displayElements.videoMessage.hidden = false;
  displayElements.videoMessage.textContent = "Menghubungkan video CCTV...";
  displayElements.video.onerror = () => {
    if (!displayActive || activeRevision !== revision) return;
    displayElements.video.hidden = true;
    displayElements.videoMessage.hidden = false;
    displayElements.videoMessage.textContent =
      "Video CCTV tidak tersedia. Periksa FFmpeg dan koneksi stream.";
    if (previewRetryTimer) window.clearTimeout(previewRetryTimer);
    previewRetryTimer = window.setTimeout(() => {
      previewRetryTimer = null;
      if (displayActive && activeRevision === revision) {
        displayElements.video.src =
          `/api/display/preview.mjpg?revision=${revision}&retry=${Date.now()}`;
      }
    }, 5000);
  };
  displayElements.video.onload = () => {
    if (activeRevision !== revision) return;
    displayElements.video.hidden = false;
    displayElements.videoMessage.hidden = true;
  };
  displayElements.video.src = `/api/display/preview.mjpg?revision=${revision}`;
}

async function updateWeather(expectedCameraKey, expectedRevision) {
  weatherRequestInFlight = true;
  try {
    const response = await fetch("/api/display/weather", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (activeCameraKey !== expectedCameraKey || activeRevision !== expectedRevision) return;
    if (data.revision !== expectedRevision) return;
    if (getCameraKey(data.current) !== expectedCameraKey) return;
    aliasCameraKey = expectedCameraKey;
    aliasCameraLabel = data.current.label;
    displayElements.cameraName.textContent = data.current.label;
    renderWeather(data.weather);
    displayElements.error.hidden = !data.error;
    displayElements.error.textContent = data.error || "";
    weatherRefreshAt = Date.now() + (data.error ? 60000 : 600000);
  } catch (error) {
    if (activeCameraKey === expectedCameraKey && activeRevision === expectedRevision) {
      displayElements.error.hidden = false;
      displayElements.error.textContent = "Prakiraan BMKG belum dapat dimuat. Mencoba kembali.";
      weatherRefreshAt = Date.now() + 60000;
    }
    console.error("Gagal memuat alias CCTV dan cuaca:", error);
  } finally {
    weatherRequestInFlight = false;
    if (
      activeCameraKey &&
      (activeCameraKey !== expectedCameraKey || activeRevision !== expectedRevision) &&
      weatherRefreshAt === 0
    ) {
      window.setTimeout(() => updateWeather(activeCameraKey, activeRevision), 0);
    }
  }
}

async function updateDisplay() {
  try {
    const response = await fetch("/api/display/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    renderDisplay(await response.json());
  } catch (error) {
    if (activeCameraKey) {
      displayElements.error.hidden = false;
      displayElements.error.textContent = "Koneksi status CCTV terputus. Mencoba kembali...";
    }
    console.error("Gagal memuat status CCTV dan cuaca:", error);
  }
}

updateDisplay();
window.setInterval(updateDisplay, 2000);
