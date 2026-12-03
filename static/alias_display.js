const aliasName = document.getElementById("alias-name");
const aliasState = document.getElementById("alias-state");

let activeCameraKey = null;
let activeRevision = null;
let nextAliasRefresh = 0;

function cameraKey(current) {
  if (!current) return null;
  return `${current.index}:${current.source_label || current.label}:${current.region || ""}`;
}

async function updateAlias(current, expectedKey, expectedRevision) {
  try {
    const response = await fetch("/api/display/camera", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (activeCameraKey !== expectedKey || activeRevision !== expectedRevision) return;
    if (data.revision !== expectedRevision) return;
    if (cameraKey(data.current) !== expectedKey) return;
    aliasName.textContent = data.current.label || current.label;
    aliasState.textContent = data.error || "";
    nextAliasRefresh = Date.now() + (data.error ? 15000 : 60000);
  } catch (error) {
    if (activeCameraKey === expectedKey) {
      aliasState.textContent = "Alias belum dapat diperbarui. Mencoba kembali...";
      nextAliasRefresh = Date.now() + 15000;
    }
    console.error("Gagal memuat alias CCTV:", error);
  }
}

async function refreshAlias() {
  try {
    const response = await fetch("/api/display/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const current = data.current;
    const key = cameraKey(current);
    const revision = data.revision;

    if (!current) {
      activeCameraKey = null;
      activeRevision = revision;
      aliasName.textContent = "Menunggu CCTV aktif...";
      aliasState.textContent = "";
      return;
    }

    if (key !== activeCameraKey || revision !== activeRevision) {
      activeCameraKey = key;
      activeRevision = revision;
      aliasName.textContent = current.label || "CCTV tidak diketahui";
      nextAliasRefresh = 0;
    }

    if (Date.now() >= nextAliasRefresh) {
      nextAliasRefresh = Date.now() + 60000;
      updateAlias(current, key, revision);
    }
  } catch (error) {
    aliasState.textContent = "Koneksi status CCTV terputus. Mencoba kembali...";
    console.error("Gagal memuat status CCTV:", error);
  }
}

refreshAlias();
window.setInterval(refreshAlias, 2000);
