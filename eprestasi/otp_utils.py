"""
Helper OTP untuk fitur Lupa Password.

- Kode 6 digit, berlaku 10 menit, SEKALI pakai. Yang disimpan di database hanya
  HMAC-nya (bukan kode mentah).
- Pengiriman:
    * Email  -> lewat Resend API (butuh RESEND_API_KEY dan RESEND_FROM_EMAIL
                di settings.py).
    * No HP  -> dikirim lewat WhatsApp (Fonnte) kalau OTP_HP_PROVIDER = 'fonnte'.
                Provider 'console' (default) hanya menulis kode ke log server --
                CUMA untuk pengembangan, siswa tidak menerima apa-apa.
  Pengaturan lengkap ada di PENGATURAN_OTP.md.
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
import resend
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)

PANJANG_OTP = 6
MASA_BERLAKU_OTP = timedelta(minutes=10)
JEDA_KIRIM_ULANG = timedelta(seconds=60)   # jarak minimal antar pengiriman
MAKS_KIRIM_PER_JAM = 5                     # batas pengiriman OTP per akun per jam
MAKS_SALAH_PER_OTP = 5                     # salah ketik sebanyak ini -> OTP hangus


def buat_kode():
    """Membuat kode OTP acak.

    Pengacak yang dipakai aman secara kriptografis, sehingga kode berikutnya
    tidak bisa ditebak dari kode-kode sebelumnya.

    Returns:
        Kode berupa teks angka sepanjang yang ditetapkan untuk OTP (6 digit).
        Angka nol di depan tetap dipertahankan.
    """
    return ''.join(secrets.choice('0123456789') for _ in range(PANJANG_OTP))


def hash_kode(user_id, kode):
    """Mengubah kode OTP menjadi sidik pengaman yang terikat pada satu akun.

    Sidik inilah yang disimpan di database, bukan kode aslinya. Karena akun
    ikut diperhitungkan, kode yang sama milik dua akun menghasilkan sidik
    yang berbeda.

    Args:
        user_id: Identitas pengguna pemilik OTP.
        kode: Kode OTP asli.

    Returns:
        Teks heksadesimal sepanjang 64 karakter. Kode dan akun yang sama
        selalu menghasilkan sidik yang sama.
    """
    # Ruang OTP hanya 1 juta kemungkinan, jadi SHA-256 polos mudah di-brute-force
    # kalau isi database bocor. Kunci rahasia membuat hash tidak bisa dihitung
    # ulang dari luar.
    kunci = settings.SECRET_KEY.encode('utf-8')
    pesan = f'{user_id}:{kode}'.encode('utf-8')
    return hmac.new(kunci, pesan, hashlib.sha256).hexdigest()


def cocok(user_id, kode, kode_hash):
    """Memeriksa apakah kode yang diketik pengguna sama dengan OTP tersimpan.

    Args:
        user_id: Identitas pemilik OTP; harus sama dengan saat sidik dibuat.
        kode: Kode yang diketik pengguna.
        kode_hash: Sidik OTP yang tersimpan di database.

    Returns:
        Benar jika kode cocok, salah jika tidak.
    """
    # compare_digest membandingkan dalam waktu konstan sehingga lama
    # pembandingan tidak membocorkan seberapa banyak karakter yang sudah benar
    # (mencegah timing attack). Jangan diganti dengan operator ``==``.
    return hmac.compare_digest(hash_kode(user_id, kode), kode_hash)


# ---------------------------------------------------------------------------
# Masking & normalisasi
# ---------------------------------------------------------------------------
def samarkan_email(email):
    """Menyembunyikan sebagian alamat email agar aman ditampilkan atau dicatat.

    Contoh: budi.santoso@gmail.com menjadi bu***@gmail.com.

    Args:
        email: Alamat email. Kosong atau tanpa tanda @ dianggap tidak valid;
            spasi di pinggir diabaikan.

    Returns:
        Alamat tersamar yang hanya menampilkan dua huruf awal dan domain.
        Untuk alamat tidak valid, hasilnya hanya tiga bintang.
    """
    email = (email or '').strip()
    if '@' not in email:
        return '***'
    lokal, domain = email.split('@', 1)
    return f'{lokal[:2]}***@{domain}'


def samarkan_hp(no_hp):
    """Menyembunyikan sebagian nomor HP agar aman ditampilkan atau dicatat.

    Contoh: 081234567890 menjadi 0812*****890.

    Args:
        no_hp: Nomor HP dalam format apa pun; spasi dan tanda baca diabaikan.

    Returns:
        Nomor tersamar yang hanya menampilkan empat digit awal dan tiga digit
        akhir. Nomor yang kurang dari delapan digit disamarkan seluruhnya.
    """
    digit = re.sub(r'\D', '', no_hp or '')
    if len(digit) < 8:
        return '*' * len(digit)
    # 7 = 4 digit awal + 3 digit akhir yang tetap terlihat.
    return f'{digit[:4]}{"*" * (len(digit) - 7)}{digit[-3:]}'


def normalisasi_hp(no_hp):
    """Menyeragamkan nomor HP Indonesia ke format internasional.

    Contoh: 081234567890 dan +6281234567890 sama-sama menjadi 6281234567890.

    Args:
        no_hp: Nomor HP berformat lokal, internasional, atau tanpa angka nol
            di depan.

    Returns:
        Deretan angka berawalan 62 tanpa tanda plus. Kosong jika masukan tidak
        berisi angka.
    """
    digit = re.sub(r'\D', '', no_hp or '')
    if digit.startswith('0'):
        digit = '62' + digit[1:]
    elif digit.startswith('8'):
        digit = '62' + digit
    return digit


# ---------------------------------------------------------------------------
# Pengiriman
# ---------------------------------------------------------------------------
def _pesan(kode, nama):
    """Menyusun isi pesan OTP untuk email maupun WhatsApp.

    Hanya dipakai di dalam modul ini.

    Args:
        kode: Kode OTP asli yang akan dikirim.
        nama: Nama penerima untuk salam pembuka.

    Returns:
        Teks pesan berisi kode, masa berlaku dalam menit, dan peringatan agar
        kode tidak dibagikan kepada siapa pun.
    """
    menit = int(MASA_BERLAKU_OTP.total_seconds() // 60)
    return (
        f'Halo {nama},\n\n'
        f'Kode OTP reset password E-Prestasi SMKN 11 Bandung kamu: {kode}\n'
        f'Berlaku {menit} menit dan hanya bisa dipakai sekali.\n\n'
        f'Jangan bagikan kode ini ke siapa pun. Kalau kamu tidak merasa meminta reset '
        f'password, abaikan pesan ini.'
    )




def kirim_otp_email(email, kode, nama):
    """Mengirim kode OTP ke email pengguna lewat layanan Resend.

    Pengiriman berlangsung lewat internet dan hasilnya dicatat di log.
    Kegagalan apa pun tidak diteruskan ke pemanggil, melainkan dilaporkan
    lewat hasil fungsi.

    Args:
        email: Alamat email tujuan.
        kode: Kode OTP asli yang dikirim.
        nama: Nama penerima untuk salam di isi pesan.

    Returns:
        Benar jika Resend menerima permintaan kirim. Salah jika pengaturan
        Resend belum lengkap, Resend tidak memberi bukti penerimaan, atau
        terjadi kegagalan. Benar belum menjamin email sudah masuk ke kotak
        masuk penerima.
    """
    try:
        api_key = getattr(settings, 'RESEND_API_KEY', '')
        from_email = getattr(settings, 'RESEND_FROM_EMAIL', '')

        if not api_key or not from_email:
            logger.error(
                'RESEND_API_KEY atau RESEND_FROM_EMAIL belum dikonfigurasi.'
            )
            return False

        resend.api_key = api_key

        hasil = resend.Emails.send({
            "from": from_email,
            "to": [email],
            "subject": "Kode OTP Reset Password - E-Prestasi",
            "text": _pesan(kode, nama),
        })

        # Hasil send() bisa berupa dict atau objek ber-atribut ``id``;
        # kedua bentuk ditangani di sini.
        email_id = (
            hasil.get('id') if isinstance(hasil, dict)
            else getattr(hasil, 'id', None)
        )

        if email_id:
            logger.info(
                'Permintaan OTP diterima Resend untuk %s',
                samarkan_email(email),
            )
            return True

        logger.error('Resend tidak mengembalikan ID email.')
        return False

    except Exception:
        logger.exception(
            'Gagal mengirim OTP lewat Resend ke %s',
            samarkan_email(email),
        )
        return False


def kirim_otp_hp(no_hp, kode, nama):
    """Mengirim kode OTP ke nomor HP sesuai penyedia layanan di pengaturan.

    Ada dua penyedia: Fonnte, yang mengirim pesan WhatsApp, dan mode console,
    yang hanya menulis kode ke log server. Mode console khusus pengembangan;
    siswa tidak menerima apa-apa.

    Args:
        no_hp: Nomor tujuan dalam format apa pun; diseragamkan sebelum dipakai.
        kode: Kode OTP asli yang dikirim.
        nama: Nama penerima untuk salam di isi pesan.

    Returns:
        Benar jika Fonnte melaporkan pengiriman berhasil. Salah jika nomor
        kosong, token Fonnte belum diisi, Fonnte menolak, atau terjadi
        gangguan jaringan, waktu tunggu habis, atau balasan tidak terbaca.
        Pada mode console, hasilnya benar hanya ketika aplikasi berjalan
        dalam mode pengembangan.

    Raises:
        Exception: Gangguan jaringan, waktu tunggu habis, dan balasan tidak
            terbaca sudah ditangani dan menjadi hasil salah. Jenis kesalahan
            lain dari pemanggilan layanan diteruskan ke pemanggil.
    """
    provider = getattr(settings, 'OTP_HP_PROVIDER', 'console')
    target = normalisasi_hp(no_hp)
    if not target:
        return False

    if provider == 'fonnte':
        token = getattr(settings, 'FONNTE_TOKEN', '')
        if not token:
            logger.error('OTP_HP_PROVIDER=fonnte tapi FONNTE_TOKEN belum diisi di settings.')
            return False
        try:
            data = urllib.parse.urlencode({
                'target': target,
                'message': _pesan(kode, nama),
                'countryCode': '62',
            }).encode('utf-8')
            req = urllib.request.Request(
                'https://api.fonnte.com/send', data=data,
                headers={'Authorization': token}, method='POST',
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                hasil = json.loads(resp.read().decode('utf-8') or '{}')
            if hasil.get('status') is True:
                return True
            logger.error('Fonnte menolak pengiriman OTP: %s', hasil.get('reason') or hasil)
            return False
        except (urllib.error.URLError, ValueError, TimeoutError):
            logger.exception('Gagal mengirim OTP lewat Fonnte ke %s', samarkan_hp(no_hp))
            return False

    # Provider 'console': hanya untuk pengembangan.
    logger.warning('[OTP console] Kode untuk %s: %s', samarkan_hp(no_hp), kode)
    # Saat DEBUG mati, hasilnya False karena kode hanya tertulis di log server
    # dan tidak sampai ke siswa.
    return bool(getattr(settings, 'DEBUG', False))