"""
Tempel 1 QR dan 1 teks ke template desain Canva, sesuai koordinat di Canva.

Persiapan : pip install "qrcode[pil]" pillow fonttools brotli
Cek posisi: python buat_qr_massal.py cek   (hanya membuat cek.png)
Semua     : python buat_qr_massal.py
"""
import csv
import io
import sys
from functools import lru_cache
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont

# ===== PENGATURAN =====
TEMPLATE = Path(r"C:\Users\Acer\Documents\template canva\templatecanva222.png")
DATA = Path(r"C:\Users\Acer\Documents\template canva\kartu qr1-100.csv")
OUTPUT = Path(r"C:\Users\Acer\Documents\template canva\hasil")

# SEMUA UKURAN DALAM CM (ubah satuan di Canva ke cm)
DESAIN_LEBAR, DESAIN_TINGGI = 11, 11

# Dari Canva: klik elemen > Position > Arrange, salin X, Y, Width, Height
QR = {"x": 6.46, "y": 6.5, "w": 2.09, "h": 2.09}
TEKS_KOTAK = {"x": 7.13, "y": 8.72, "w": 0.66, "h": 0.17}

TEKS = "{pin_claim}"        # boleh memakai nama kolom CSV
TEKS_WARNA = "#000000"
FONT = r"C:\Users\Acer\Documents\template canva\b2d44b01-64eb-4109-b6f8-6fe8f3d4da811427.6aeb6748-baf0-4333-af02-f49fcc0cec71.ttf"
# ======================


def baca_data():
    with DATA.open(newline="", encoding="utf-8-sig") as f:
        awal = f.readline()
        f.seek(0)
        pemisah = ";" if ";" in awal else ","
        rows = list(csv.DictReader(f, delimiter=pemisah))
    if not rows or not {"token", "url_chip_dan_qr"} <= rows[0].keys():
        sys.exit("CSV harus punya kolom 'token' dan 'url_chip_dan_qr'")
    return rows


def ke_pixel(kotak, skala):
    return {k: round(v * skala) for k, v in kotak.items()}


@lru_cache(maxsize=1)
def data_font():
    """Baca file font sekali saja; .woff/.woff2 diubah ke TTF/OTF di memori."""
    berkas = Path(FONT)
    if berkas.suffix.lower() not in (".woff", ".woff2"):
        return None
    if not berkas.exists():
        sys.exit(f"Font tidak ditemukan: {FONT}")
    from fontTools.ttLib import TTFont

    font = TTFont(berkas)
    huruf = font.getBestCmap()
    font.flavor = None
    hasil = io.BytesIO()
    font.save(hasil)
    return hasil.getvalue(), frozenset(huruf)


def muat_font(ukuran, teks=""):
    isi = data_font()
    if isi:
        data, huruf = isi
        kurang = sorted({c for c in teks if ord(c) not in huruf})
        if kurang:
            sys.exit(f"Font ini tidak punya karakter: {' '.join(kurang)}")
        return ImageFont.truetype(io.BytesIO(data), ukuran)
    try:
        return ImageFont.truetype(FONT, ukuran)
    except OSError:
        sys.exit(f"Font tidak bisa dibaca: {FONT}")


def tempel_qr(kartu, url, kotak):
    sisi = min(kotak["w"], kotak["h"])
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=0
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").get_image()
    img = img.convert("RGB").resize((sisi, sisi), Image.NEAREST)
    kartu.paste(img, (kotak["x"], kotak["y"]))


def tempel_teks(kartu, teks, kotak):
    """Teks di tengah kotak; ukuran font mengecil sampai muat."""
    draw = ImageDraw.Draw(kartu)
    ukuran = max(kotak["h"], 8)
    font = muat_font(ukuran, teks)
    while ukuran > 8:
        kiri, atas, kanan, bawah = draw.textbbox((0, 0), teks, font=font)
        if kanan - kiri <= kotak["w"] and bawah - atas <= kotak["h"]:
            break
        ukuran -= 1
        font = muat_font(ukuran, teks)
    tengah = (kotak["x"] + kotak["w"] / 2, kotak["y"] + kotak["h"] / 2)
    draw.text(tengah, teks, font=font, fill=TEKS_WARNA, anchor="mm")


def main():
    for berkas in (TEMPLATE, DATA):
        if not berkas.exists():
            sys.exit(f"{berkas} tidak ditemukan")

    asli = Image.open(TEMPLATE).convert("RGBA")
    dasar = Image.new("RGBA", asli.size, "white")
    dasar.alpha_composite(asli)
    dasar = dasar.convert("RGB")

    # Export Canva bisa lebih besar dari desain (mis. 2x), jadi diskalakan
    skala = dasar.width / DESAIN_LEBAR
    if abs(dasar.height - DESAIN_TINGGI * skala) > 0.01 * dasar.height:
        sys.exit("Rasio template.png tidak sama dengan DESAIN_LEBAR x DESAIN_TINGGI")
    dpi = skala * 2.54   # supaya tercetak sesuai ukuran cm
    kotak_qr = ke_pixel(QR, skala)
    kotak_teks = ke_pixel(TEKS_KOTAK, skala)

    def buat_kartu(row):
        kartu = dasar.copy()
        tempel_qr(kartu, row["url_chip_dan_qr"].strip(), kotak_qr)
        tempel_teks(kartu, TEKS.format(**row), kotak_teks)
        return kartu

    rows = baca_data()
    if sys.argv[1:] == ["cek"]:
        buat_kartu(rows[0]).save("cek.png")
        print("cek.png dibuat, periksa posisi QR dan teks")
        return

    OUTPUT.mkdir(exist_ok=True)
    halaman = []
    for nomor, row in enumerate(rows, 1):
        kartu = buat_kartu(row)
        kartu.save(OUTPUT / f"{nomor:03d}_{row['token'].strip()}.png", dpi=(dpi, dpi))
        halaman.append(kartu)

    halaman[0].save(
        OUTPUT / "semua.pdf",
        save_all=True,
        append_images=halaman[1:],
        resolution=dpi,
    )
    print(f"Selesai: {len(halaman)} desain di folder '{OUTPUT}'")


if __name__ == "__main__":
    main()