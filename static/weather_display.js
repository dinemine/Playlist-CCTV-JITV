const weatherElements = {
  alias: document.getElementById("weather-alias"),
  temperature: document.getElementById("weather-temperature"),
  icon: document.getElementById("weather-icon"),
  description: document.getElementById("weather-description"),
  wind: document.getElementById("weather-wind"),
  humidity: document.getElementById("weather-humidity"),
  state: document.getElementById("weather-state"),
};

let activeRevision = null;
let weatherLoadedRevision = null;
let weatherRequestInFlight = false;
let hasActiveCamera = false;
let nextWeatherRefresh = 0;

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

function renderWeather(data) {
  const current = data.current;
  const weather = data.weather;
  weatherElements.alias.textContent = current.label || "Lokasi CCTV aktif";
  weatherElements.temperature.textContent =
    weather && weather.temperature != null ? `${weather.temperature}°` : "--°";
  weatherElements.icon.textContent =
    weather ? weatherIcon(weather.weather_code) : "⛅";
  weatherElements.description.textContent =
    weather ? weather.description : "Prakiraan cuaca belum tersedia";
  weatherElements.wind.textContent =
    weather && weather.wind_speed != null ? `${weather.wind_speed} km/jam` : "--";
  weatherElements.humidity.textContent =
    weather && weather.humidity != null ? `${weather.humidity}%` : "--";
  weatherElements.state.textContent = data.error || "";
}

function renderPending(label) {
  weatherElements.alias.textContent = label || "Memuat lokasi CCTV...";
  weatherElements.temperature.textContent = "--°";
  weatherElements.icon.textContent = "⛅";
  weatherElements.description.textContent = "Memuat prakiraan untuk CCTV aktif...";
  weatherElements.wind.textContent = "--";
  weatherElements.humidity.textContent = "--";
  weatherElements.state.textContent = "";
}

function renderNoCamera() {
  weatherElements.alias.textContent = "Menunggu CCTV aktif...";
  weatherElements.temperature.textContent = "--°";
  weatherElements.icon.textContent = "⛅";
  weatherElements.description.textContent = "Belum ada kamera yang ditayangkan";
  weatherElements.wind.textContent = "--";
  weatherElements.humidity.textContent = "--";
  weatherElements.state.textContent = "";
}

async function updateWeather(expectedRevision) {
  if (weatherRequestInFlight || !hasActiveCamera) return;
  weatherRequestInFlight = true;
  try {
    const response = await fetch("/api/display/weather", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (activeRevision !== expectedRevision || data.revision !== expectedRevision) return;
    if (!data.current) {
      weatherLoadedRevision = expectedRevision;
      nextWeatherRefresh = Date.now() + 15000;
      return;
    }
    renderWeather(data);
    weatherLoadedRevision = expectedRevision;
    nextWeatherRefresh = Date.now() + (data.error ? 60000 : 600000);
  } catch (error) {
    if (activeRevision === expectedRevision) {
      weatherLoadedRevision = expectedRevision;
      weatherElements.state.textContent = "Koneksi data cuaca terputus. Mencoba kembali...";
      nextWeatherRefresh = Date.now() + 15000;
    }
    console.error("Gagal memuat prakiraan cuaca:", error);
  } finally {
    weatherRequestInFlight = false;
    if (hasActiveCamera && activeRevision !== expectedRevision) {
      updateWeather(activeRevision);
    }
  }
}

async function updateCameraStatus() {
  try {
    const response = await fetch("/api/display/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const current = data.current;

    if (!current) {
      hasActiveCamera = false;
      activeRevision = data.revision;
      weatherLoadedRevision = null;
      nextWeatherRefresh = 0;
      renderNoCamera();
      return;
    }

    hasActiveCamera = true;
    if (activeRevision !== data.revision) {
      activeRevision = data.revision;
      weatherLoadedRevision = null;
      nextWeatherRefresh = 0;
      renderPending(current.label);
    }

    if (
      weatherLoadedRevision !== activeRevision ||
      Date.now() >= nextWeatherRefresh
    ) {
      updateWeather(activeRevision);
    }
  } catch (error) {
    weatherElements.state.textContent = "Koneksi status CCTV terputus. Mencoba kembali...";
    console.error("Gagal memuat status CCTV untuk cuaca:", error);
  }
}

updateCameraStatus();
window.setInterval(updateCameraStatus, 2000);
