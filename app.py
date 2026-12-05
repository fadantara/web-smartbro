from flask import Flask, render_template, request, jsonify
from flask_cors import CORS
import requests
from datetime import datetime
import time
import json
import os
import threading

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})

# ==========================================
# KONFIGURASI TELEGRAM BOT
# ==========================================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "9114857595:AAHvF7CiWz8R2jAw-5HhD-K1TQ8uNNnwDxY")
FILE_SUBSCRIBERS = os.environ.get("FILE_SUBSCRIBERS", "subscribers.json")
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "5943406406")

COOLDOWN_NOTIFIKASI = 900
waktu_notif_terakhir = 0
status_cuaca_sebelumnya = "Berawan"
waktu_update_esp_terakhir = 0

# Penyimpanan Log Per Menit dalam 1 Jam Berjalan (:00 s/d :59)
jam_log_aktif = ""
menit_log_terakhir = ""
daftar_log_menit = []

# ==========================================
# MANAJEMEN DAFTAR PENERIMA (SUBSCRIBERS)
# ==========================================
def muat_subscribers():
    default_data = {
        ADMIN_CHAT_ID: {
            "nama": "Admin SMART BRO",
            "username": "-",
            "waktu_daftar": "Default Admin"
        }
    }
    if os.path.exists(FILE_SUBSCRIBERS):
        try:
            with open(FILE_SUBSCRIBERS, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    migrated = {}
                    for cid in data:
                        migrated[str(cid)] = {
                            "nama": "Admin SMART BRO" if str(cid) == ADMIN_CHAT_ID else "Pengguna Terdaftar",
                            "username": "-",
                            "waktu_daftar": "-"
                        }
                    data = migrated
                if ADMIN_CHAT_ID not in data:
                    data[ADMIN_CHAT_ID] = default_data[ADMIN_CHAT_ID]
                return data
        except Exception:
            pass
    return default_data

def simpan_subscribers(data_dict):
    folder = os.path.dirname(os.path.abspath(FILE_SUBSCRIBERS))
    if folder and not os.path.exists(folder):
        os.makedirs(folder, exist_ok=True)
    try:
        with open(FILE_SUBSCRIBERS, "w", encoding="utf-8") as f:
            json.dump(data_dict, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[SUBSCRIBERS] Gagal menyimpan {FILE_SUBSCRIBERS}: {e}")


def ambil_profil_telegram(chat_id):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getChat"
    try:
        res = requests.get(url, params={"chat_id": str(chat_id)}, timeout=5)
        if res.status_code == 200:
            data = res.json().get("result", {})
            first = data.get("first_name", "")
            last = data.get("last_name", "")
            nama = f"{first} {last}".strip() or data.get("title", "Pengguna")
            username = f"@{data['username']}" if data.get("username") else "Tanpa username"
            return nama, username
    except Exception as e:
        print(f"[TELEGRAM] Gagal ambil profil {chat_id}: {e}")
    return None, None

subscribers = muat_subscribers()
simpan_subscribers(subscribers)

# ==========================================
# PENYIMPANAN DATA REAL-TIME DI SERVER
# ==========================================
data_terbaru = {
    "tanggal": datetime.now().strftime("%Y-%m-%d"),
    "waktu": "--:--:--",
    "jam_int": datetime.now().hour,
    "hari_index": (datetime.now().weekday() + 1) % 7,
    "cuaca": "Menunggu Data...",
    "curah_saat_ini": 0.0,
    "akumulasi_harian": 0.0,
    "jumlah_tip": 0,
    "status_siaga": "NORMAL",
    "riwayat_jam": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "riwayat_harian": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "log_menit": [],
    "status_koneksi": "OFFLINE"
}

def kirim_pesan_tunggal(chat_id, teks):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    teks_bersih = teks.replace("*", "").replace("`", "")
    payload = {
        "chat_id": str(chat_id),
        "text": teks_bersih
    }
    try:
        res = requests.post(url, json=payload, timeout=10)
        if res.status_code != 200:
            print(f"[TELEGRAM GAGAL] Status {res.status_code}: {res.text}")
    except Exception as e:
        print(f"[TELEGRAM] Error kirim ke {chat_id}: {e}")

def kirim_peringatan_telegram(cuaca, curah_menit, akumulasi_harian, status_siaga, waktu):
    global subscribers
    subscribers = muat_subscribers()

    pesan = (
        f"🚨 PERINGATAN DINI CUACA - SMART BRO 🚨\n\n"
        f"🌧️ Status Cuaca: {cuaca}\n"
        f"⚠️ Level Siaga: {status_siaga}\n"
        f"💧 Intensitas Saat Ini: {curah_menit:.1f} mm/menit\n"
        f"📊 Akumulasi Hari Ini: {akumulasi_harian:.1f} mm\n"
        f"🕒 Waktu Pantau: {waktu} WIB\n\n"
        f"Harap waspada potensi genangan atau peningkatan debit air di wilayah pantauan."
    )

    for chat_id, info in subscribers.items():
        kirim_pesan_tunggal(chat_id, pesan)

# ==========================================
# LISTENER OTOMATIS PERINTAH TELEGRAM
# ==========================================
def dengarkan_perintah_telegram():
    global subscribers
    last_update_id = 0

    try:
        requests.get(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/deleteWebhook", timeout=5)
    except Exception:
        pass

    print("[TELEGRAM BOT] Listener aktif memantau perintah...")

    while True:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates"
            params = {"offset": last_update_id + 1, "timeout": 15}
            res = requests.get(url, params=params, timeout=20)

            if res.status_code == 200:
                updates = res.json().get("result", [])
                for item in updates:
                    last_update_id = item["update_id"]
                    message = item.get("message", {})
                    text = message.get("text", "").strip()
                    chat = message.get("chat", {})
                    chat_id = str(chat.get("id", ""))

                    first_name = chat.get("first_name", "")
                    last_name = chat.get("last_name", "")
                    nama_lengkap = f"{first_name} {last_name}".strip() or "Pengguna"
                    username = f"@{chat['username']}" if chat.get("username") else "Tanpa username"

                    if not chat_id:
                        continue

                    if text.startswith("/start"):
                        pengguna_baru = chat_id not in subscribers
                        waktu_sekarang = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                        subscribers[chat_id] = {
                            "nama": nama_lengkap,
                            "username": username,
                            "waktu_daftar": waktu_sekarang
                        }
                        simpan_subscribers(subscribers)

                        if pengguna_baru and chat_id != ADMIN_CHAT_ID:
                            info_admin = (
                                f"🔔 PENGGUNA BARU TERDAFTAR\n\n"
                                f"👤 Nama: {nama_lengkap}\n"
                                f"🆔 Username: {username}\n"
                                f"🔢 Chat ID: {chat_id}\n"
                                f"🕒 Waktu: {waktu_sekarang}\n"
                                f"👥 Total Penerima: {len(subscribers)} orang"
                            )
                            kirim_pesan_tunggal(ADMIN_CHAT_ID, info_admin)

                        balasan = (
                            f"👋 Halo {nama_lengkap}!\n\n"
                            f"✅ Akun Anda berhasil terdaftar pada sistem peringatan dini cuaca SMART BRO.\n"
                            f"Anda akan otomatis menerima notifikasi apabila curah hujan mencapai kategori Hujan Lebat (> 50 mm).\n\n"
                            f"Perintah tersedia:\n"
                            f"• /status - Cek kondisi curah hujan terkini\n"
                            f"• /stop - Berhenti menerima notifikasi"
                        )
                        kirim_pesan_tunggal(chat_id, balasan)

                    elif text.startswith("/stop"):
                        if chat_id in subscribers:
                            del subscribers[chat_id]
                            simpan_subscribers(subscribers)
                            if chat_id != ADMIN_CHAT_ID:
                                kirim_pesan_tunggal(ADMIN_CHAT_ID, f"ℹ️ Pengguna {nama_lengkap} ({username}) berhenti berlangganan notifikasi.")
                        kirim_pesan_tunggal(chat_id, "🔕 Anda telah berhenti berlangganan notifikasi SMART BRO. Ketik /start kapan saja untuk mengaktifkan kembali.")

                    elif text.startswith("/status"):
                        if waktu_update_esp_terakhir == 0 or (time.time() - waktu_update_esp_terakhir > 15):
                            data_terbaru["status_koneksi"] = "OFFLINE"

                        balasan = (
                            f"📊 STATUS PANTAUAN SMART BRO\n\n"
                            f"• Koneksi Sensor: {data_terbaru['status_koneksi']}\n"
                            f"• Cuaca: {data_terbaru['cuaca']}\n"
                            f"• Level Siaga: {data_terbaru['status_siaga']}\n"
                            f"• Intensitas: {data_terbaru['curah_saat_ini']:.1f} mm/menit\n"
                            f"• Akumulasi Hari Ini: {data_terbaru['akumulasi_harian']:.1f} mm\n"
                            f"• Waktu Terakhir: {data_terbaru['waktu']} WIB"
                        )
                        kirim_pesan_tunggal(chat_id, balasan)

                    elif text.startswith("/pengguna") and chat_id == ADMIN_CHAT_ID:
                        subscribers = muat_subscribers()
                        ada_perubahan = False
                        daftar_teks = f"👥 DAFTAR PENERIMA NOTIFIKASI ({len(subscribers)} Orang)\n\n"

                        for idx, (cid, info) in enumerate(subscribers.items(), start=1):
                            if info.get("nama") in ["Pengguna Terdaftar", "Admin SMART BRO", "-"]:
                                nama_asli, user_asli = ambil_profil_telegram(cid)
                                if nama_asli:
                                    info["nama"] = nama_asli
                                    info["username"] = user_asli
                                    subscribers[cid] = info
                                    ada_perubahan = True

                            daftar_teks += f"{idx}. {info['nama']} ({info['username']})\n   ID: {cid} | Daftar: {info['waktu_daftar']}\n"

                        if ada_perubahan:
                            simpan_subscribers(subscribers)

                        kirim_pesan_tunggal(ADMIN_CHAT_ID, daftar_teks)
            else:
                time.sleep(3)

        except Exception as e:
            print(f"[TELEGRAM BOT] Error polling: {e}")
            time.sleep(3)

# ==========================================
# INISIALISASI BOT THREAD (AKTIF SAAT IMPORT / GUNICORN)
# ==========================================
_bot_thread_started = False
_bot_thread_lock = threading.Lock()

def mulai_bot_telegram():
    global _bot_thread_started
    with _bot_thread_lock:
        if not _bot_thread_started:
            thread_bot = threading.Thread(target=dengarkan_perintah_telegram, daemon=True)
            thread_bot.start()
            _bot_thread_started = True

mulai_bot_telegram()

# ==========================================
# ROUTE HALAMAN WEB UTAMA
# ==========================================
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/data", methods=["GET"])
def get_data():
    if waktu_update_esp_terakhir == 0 or (time.time() - waktu_update_esp_terakhir > 15):
        data_terbaru["status_koneksi"] = "OFFLINE"
    data_terbaru["log_menit"] = daftar_log_menit
    return jsonify(data_terbaru)

@app.route("/api/subscribers", methods=["GET"])
def get_subscribers():
    subscribers_terkini = muat_subscribers()
    return jsonify({
        "total_penerima": len(subscribers_terkini),
        "pengguna": subscribers_terkini
    })

# ==========================================
# ENDPOINT API PENERIMA DATA DARI ESP32 (POST)
# ==========================================
@app.route("/api/update", methods=["POST"])
def update_data():
    global data_terbaru, waktu_notif_terakhir, status_cuaca_sebelumnya, waktu_update_esp_terakhir
    global jam_log_aktif, menit_log_terakhir, daftar_log_menit

    payload = request.get_json(silent=True)
    if not payload:
        return jsonify({"status": "error", "message": "Data JSON tidak valid"}), 400

    if "tanggal" not in payload or not payload["tanggal"]:
        payload["tanggal"] = datetime.now().strftime("%Y-%m-%d")

    data_terbaru.update(payload)
    data_terbaru["status_koneksi"] = "ONLINE"
    waktu_update_esp_terakhir = time.time()

    cuaca_sekarang = str(data_terbaru.get("cuaca", "")).strip()
    curah_menit = float(data_terbaru.get("curah_saat_ini", 0.0))
    akumulasi = float(data_terbaru.get("akumulasi_harian", 0.0))
    siaga = str(data_terbaru.get("status_siaga", "NORMAL")).strip()
    waktu = str(data_terbaru.get("waktu", datetime.now().strftime("%H:%M:%S")))

    # ==========================================
    # PENCATATAN LOG PER MENIT (:00 s/d :59) & RESET TIAP GANTI JAM
    # ==========================================
    if len(waktu) >= 5 and ":" in waktu:
        jam_sekarang = waktu[:2]       # Contoh: "15"
        menit_sekarang = waktu[:5]     # Contoh: "15:27"

        # Jika berganti jam (misal dari 15 ke 16), hapus seluruh riwayat jam sebelumnya
        if jam_log_aktif != "" and jam_sekarang != jam_log_aktif:
            daftar_log_menit = []
            menit_log_terakhir = ""
        jam_log_aktif = jam_sekarang

        # Catat setiap menit baru (maksimal 60 entri dalam 1 jam)
        if menit_sekarang != menit_log_terakhir:
            menit_log_terakhir = menit_sekarang
            daftar_log_menit.insert(0, {
                "waktu": menit_sekarang,
                "nilai": round(curah_menit, 1)
            })
        elif len(daftar_log_menit) > 0:
            # Perbarui nilai pada menit berjalan jika terjadi tambahan hujan di menit yang sama
            daftar_log_menit[0]["nilai"] = round(curah_menit, 1)

    print(f"[ESP32 UPDATE] {waktu} | {cuaca_sekarang} | Harian: {akumulasi} mm | {siaga}")

    kondisi_bahaya = cuaca_sekarang in ["Hujan Lebat", "Hujan Sangat Lebat", "Hujan Ekstrem"] or siaga in ["SIAGA 2", "SIAGA 3"]

    sekarang = time.time()
    if kondisi_bahaya:
        if (cuaca_sekarang != status_cuaca_sebelumnya) or (sekarang - waktu_notif_terakhir >= COOLDOWN_NOTIFIKASI):
            kirim_peringatan_telegram(cuaca_sekarang, curah_menit, akumulasi, siaga, waktu)
            waktu_notif_terakhir = sekarang

    status_cuaca_sebelumnya = cuaca_sekarang

    return jsonify({"status": "success", "message": "Data diterima server"}), 200

@app.route("/api/tes-telegram", methods=["GET"])
def tes_telegram():
    kirim_peringatan_telegram(
        cuaca="Hujan Lebat (SIMULASI)",
        curah_menit=1.4,
        akumulasi_harian=55.2,
        status_siaga="SIAGA 2",
        waktu=datetime.now().strftime("%H:%M:%S")
    )
    subscribers_terkini = muat_subscribers()
    return jsonify({
        "status": "success",
        "total_penerima": len(subscribers_terkini),
        "message": "Pesan simulasi terkirim ke semua pelanggan terdaftar!"
    })

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)