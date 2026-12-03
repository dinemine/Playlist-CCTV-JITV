# Raspi Playlist Dashboard (JITV Playout System)

Dashboard web untuk memutar stream CCTV secara bergiliran di Raspberry Pi maupun server streaming. Playlist CCTV diimpor dari file **XSPF** (format playlist VLC), dapat dipilih dari dashboard, dan disimpan agar rotasi berlanjut setelah aplikasi dimulai ulang. Dashboard menyediakan pilihan *dual backend* player (**MPV** untuk output HDMI fisik atau **FFmpeg** untuk streaming RTMP langsung tanpa display).

---

## 1. Fitur Utama & Cara Kerja

- **Rotasi CCTV Otomatis**:
  Stream dari playlist XSPF diputar berurutan dan berganti otomatis setelah durasi yang dapat diatur (5–3600 detik per CCTV). Backend FFmpeg melewati CCTV yang tidak menghasilkan frame selama 10 detik dan terus memindai kamera berikutnya. Status CCTV mati/sehat ditampilkan pada kolom kondisi di daftar rundown. Playlist aktif dan durasi rotasi disimpan dan dipulihkan saat aplikasi mulai.
- **Dukungan Dual Backend Player (`make_controller`)**:
  - **MPV (`DASHBOARD_PLAYER=mpv`)**: Mengendalikan instance MPV persisten via IPC socket (`/tmp/mpvsocket`). Digunakan pada Raspberry Pi yang terhubung via kabel HDMI ke hardware encoder eksternal. Di Windows (lingkungan dev lokal), sistem otomatis memakai *mock controller* bila MPV tidak dipasang.
  - **FFmpeg (`DASHBOARD_PLAYER=ffmpeg`)**: Menjalankan child process FFmpeg sebagai transcoder dan publisher RTMP langsung ke server target (`DASHBOARD_RTMP_URL`). Mode ini berjalan secara *headless* (tanpa display, tanpa kabel HDMI, dan tanpa hardware encoder eksternal terpisah).
- **Daftar CCTV XSPF**:
  Nama CCTV dibaca dari anotasi `Alias:` dan wilayah dari `Wilayah:`; jika alias tidak tersedia, judul track digunakan. URL stream `http`, `https`, `rtmp`, `rtmps`, dan `rtsp` didukung. URL duplikat atau skema lain dilewati.
- **Preview CCTV di Dashboard**:
  FFmpeg menyalurkan CCTV aktif sebagai MJPEG agar video RTMP/HLS dapat ditampilkan di browser. Preview memerlukan FFmpeg; jika tab/dashboard lain meminta preview, sesi sebelumnya dihentikan agar tidak menumpuk koneksi stream.
- **Layar Publik CCTV & Cuaca**:
  Tombol di dashboard membuka tampilan `/cctv` khusus alias CCTV dan `/cuaca` khusus prakiraan BMKG. Keduanya mengikuti revisi kamera aktif yang sama, sehingga data dari permintaan lama diabaikan saat kamera berganti; data alias di-cache 5 menit dan prakiraan 10 menit. Halaman `/monitor` tetap menyediakan tampilan gabungan.
- **Rundown Playlist Interaktif**:
  Operator dapat melihat semua CCTV dan wilayah pada playlist tersimpan, serta mengaktifkan atau menghapus playlist.

---

## 2. Instalasi di Raspberry Pi

```bash
# 1. Salin folder proyek ke Raspberry Pi (misal ke /home/eksan/raspi-dashboard)
scp -r raspi-dashboard eksan@<ip-pi>:/home/eksan/

# 2. SSH ke Raspberry Pi dan masuk ke folder proyek
ssh eksan@<ip-pi>
cd /home/eksan/raspi-dashboard

# 3. Buat virtual environment & install dependency
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 4. Install MPV dan/atau FFmpeg sesuai backend yang akan digunakan
sudo apt update
sudo apt install -y mpv ffmpeg
```

---

## 3. Set Username & Password

Hindari menggunakan kredensial default. Generate password hash dengan script Python:

```bash
source venv/bin/activate
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('PASSWORD_KAMU'))"
```

Simpan string hash yang dihasilkan (format `scrypt:...` atau `pbkdf2:...`) ke environment variable `DASHBOARD_PASSWORD_HASH`.

---

## 4. Konfigurasi (Environment Variables)

Aplikasi membaca konfigurasi melalui environment variables:

| Variabel | Default | Keterangan |
|---|---|---|
| `DASHBOARD_USERNAME` | `admin` | Username login dashboard web |
| `DASHBOARD_PASSWORD_HASH` | (hash dari `changeme123`) | Hash password admin (**Wajib diganti**) |
| `DASHBOARD_SECRET_KEY` | `please-change-this-secret-key` | Secret key session Flask (**Wajib diganti**) |
| `DASHBOARD_VIDEO_ROOT` | `/mnt/videoserver` | Folder root pustaka video (lokal / mount Samba) |
| `DASHBOARD_PLAYER` | (auto / `mpv`) | Backend player: `mpv` (HDMI/Mock) atau `ffmpeg` (RTMP headless) |
| `DASHBOARD_RTMP_URL` | `""` | URL RTMP tujuan publish (wajib diisi jika `DASHBOARD_PLAYER=ffmpeg`) |
| `DASHBOARD_ENCODER` | `libx264` | Video encoder untuk FFmpeg (`h264_v4l2m2m`, `libx264`, atau `copy`) |
| `DASHBOARD_FPS` | `25` | Output frame rate untuk streaming FFmpeg |
| `VIDEO_DELAY` | `3` | Delay buffer output FFmpeg dalam detik |
| `CCTV_RTMP` | `rtmp://172.16.16.222:1935/live/livecctv` | URL RTMP relay sumber live CCTV bila tersedia |
| `CCTV_CAMERA_DIRECTORY_URL` | `http://202.169.232.241:8030/daftar_kamera` | Direktori alias kamera dan kode ADM4 |
| `CCTV_CAMERA_CREATE_URL` | `http://202.169.232.241:8030/kamera/tambah` | Form pendaftaran kamera pada layanan direktori |

Halaman publik `/cctv`, `/cuaca`, dan `/monitor` tidak memerlukan login agar dapat dibuka pada layar monitor. Aplikasi tetap memakai port yang sudah dikonfigurasi untuk instalasi (5000 saat dijalankan langsung, atau port Gunicorn/Docker); bila alamat monitor memakai port 5055, teruskan port tersebut ke port aplikasi melalui konfigurasi proxy yang ada.

### Contoh Menjalankan Manual (Testing / Development):

**Mode MPV (Hardware/Display):**
```bash
export DASHBOARD_USERNAME="admin"
export DASHBOARD_PASSWORD_HASH='hasil-hash-password'
export DASHBOARD_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export DASHBOARD_VIDEO_ROOT="/mnt/videoserver"
export DASHBOARD_PLAYER="mpv"
python3 app.py
```

**Mode FFmpeg (RTMP Headless):**
```bash
export DASHBOARD_USERNAME="admin"
export DASHBOARD_PASSWORD_HASH='hasil-hash-password'
export DASHBOARD_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export DASHBOARD_VIDEO_ROOT="/mnt/videoserver"
export DASHBOARD_PLAYER="ffmpeg"
export DASHBOARD_RTMP_URL="rtmp://server-tujuan:1935/live/jitv"
export DASHBOARD_ENCODER="h264_v4l2m2m"
export DASHBOARD_FPS="25"
python3 app.py
```

Buka browser ke `http://<ip-perangkat>:5000`.

---

## 5. Panduan Operasional Dashboard

1. **Impor Playlist CCTV**:
   - Di panel **Playlist CCTV Tersimpan**, pilih satu atau beberapa file `.xspf`, lalu klik **Impor XSPF**.
   - Setiap `<track>` dengan URL stream didukung menjadi satu CCTV. Nama playlist berasal dari `<title>` XSPF; jika kosong, nama file digunakan.
   - Playlist pertama yang diimpor otomatis diaktifkan. Playlist lain dapat diaktifkan melalui tombol **Aktifkan**.
   - Klik **👁 Daftar** pada playlist tujuan untuk membuka form **Tambah CCTV ke daftar ini**. Isi URL stream, nama/title, alias, wilayah, dan kode ADM4 BMKG; latitude dan longitude opsional tetapi harus diisi berpasangan.
   - Saat dikirim, aplikasi mendaftarkan kamera ke layanan `daftar_kamera` lalu menautkannya ke playlist yang sedang dibuka. Pendaftaran hanya dianggap berhasil setelah kamera muncul kembali pada endpoint direktori. Skema `http`, `https`, `rtsp`, `rtmp`, dan `rtmps` didukung.
   - Aplikasi server perlu dapat mengakses `CCTV_CAMERA_CREATE_URL` dan `CCTV_CAMERA_DIRECTORY_URL`. Bila pendaftaran gagal diverifikasi, kamera tidak ditambahkan ke playlist dan pesan error ditampilkan; jika layanan menambahkan data tetapi koneksi verifikasi terputus, kirim ulang untuk menautkan kamera yang sudah terdaftar.
2. **Inspeksi Playlist CCTV**:
   - Klik tombol **👁 Daftar** pada playlist untuk melihat seluruh CCTV dan wilayahnya.
3. **Mengatur Durasi Rotasi**:
   - Masukkan durasi tampil tiap CCTV dalam rentang 5–3600 detik.
   - Durasi yang baru disimpan berlaku saat CCTV berikutnya mulai ditampilkan.
4. **Memantau Rotasi**:
   - Panel status menunjukkan CCTV yang sedang dan akan ditampilkan.
   - Panel **Yang Sedang Berjalan di Player** menampilkan riwayat rotasi, CCTV saat ini (dilengkapi timer), dan urutan berikutnya.

---

## 6. Uji Coba Backend FFmpeg Lokal

Untuk menguji output RTMP secara lokal:
1. Jalankan server RTMP lokal seperti **MediaMTX**.
2. Set variabel environment:
   ```powershell
   $env:DASHBOARD_VIDEO_ROOT = "D:\TestVideo"
   $env:DASHBOARD_PLAYER = "ffmpeg"
   $env:DASHBOARD_RTMP_URL = "rtmp://127.0.0.1:1935/live/jitv"
   $env:DASHBOARD_ENCODER = "libx264"
   python app.py
   ```
3. Putar stream RTMP melalui VLC (`rtmp://127.0.0.1:1935/live/jitv`) atau WebRTC/HLS MediaMTX.

---

## 7. Menjalankan Otomatis Saat Boot (Systemd)

Service systemd memastikan dashboard dan background playout selalu aktif kembali setelah reboot:

1. Edit file `raspi-dashboard.service` sesuai konfigurasi server/Pi kamu:
   - Ganti `DASHBOARD_PASSWORD_HASH` dan `DASHBOARD_SECRET_KEY`.
   - Sesuaikan `DASHBOARD_VIDEO_ROOT` dengan mount point video (`/mnt/videoserver`).
   - Pilih backend `DASHBOARD_PLAYER=mpv` atau `DASHBOARD_PLAYER=ffmpeg`.
   - Jika memakai FFmpeg, isi `DASHBOARD_RTMP_URL` dan `DASHBOARD_ENCODER`.
2. Pasang dan aktifkan service:
   ```bash
   sudo cp raspi-dashboard.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable raspi-dashboard
   sudo systemctl restart raspi-dashboard
   ```
3. Cek status service:
   ```bash
   sudo systemctl status raspi-dashboard
   ```

---

## 8. Struktur File

```text
playlist-dashboard-jitv/
├── app.py                      # Server Flask, routing web & REST API
├── cctv_rotation.py            # Parser XSPF, penyimpanan playlist, dan mesin rotasi CCTV
├── precision_scheduler.py      # Mesin jadwal video lama (tidak digunakan oleh rotasi CCTV)
├── mpv_controller.py           # Controller player MPV (IPC socket) + factory make_controller()
├── ffmpeg_controller.py        # Controller player FFmpeg headless + RTMP publisher
├── generate_playlist.py        # Script CLI pembuat .playlist presisi via ffprobe
├── requirements.txt            # Daftar pustaka Python yang dibutuhkan
├── raspi-dashboard.service     # Unit file systemd untuk auto-start Raspberry Pi
├── settings.json               # Konfigurasi persistensi lokal (ambang refresh player)
├── templates/
│   ├── login.html              # Template halaman login
│   └── dashboard.html          # Template halaman utama dashboard
└── static/
    ├── style.css               # Desain antarmuka dashboard (dark theme)
    └── app.js                  # Logika JavaScript frontend, polling status, & modal
```

---

## 9. Catatan & Keamanan

- **Format Video yang Didukung**: `.mp4`, `.mkv`, `.avi`, `.mov`, `.ts`, `.m4v`.
- **Path Sandboxing**: Penelusuran folder dibatasi hanya di dalam direktori `DASHBOARD_VIDEO_ROOT`. Upaya *path traversal* (seperti `../`) ditolak secara otomatis.
- **Kredensial & URL RTMP**: Jangan mencantumkan URL RTMP produksi, stream key, ataupun hash password ke dalam commit Git publik. Gunakan environment variables atau systemd drop-in override (`sudo systemctl edit raspi-dashboard`).
- **Akses Jaringan**: Dashboard belum memiliki enkripsi HTTPS bawaan. Jika diakses melalui jaringan publik atau internet, tempatkan aplikasi di belakang reverse proxy (seperti Nginx) dengan SSL/TLS atau gunakan SSH tunneling.
"# Playlist-CCTV-JITV" 
