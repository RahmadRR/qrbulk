#!/usr/bin/env python3
"""Baca isi chip NTAG (213/215/216) memakai PN532 (UART lewat CP2102).

Cara pakai:
    python baca_ntag.py                          (baca terus: tempelkan chip satu per satu, Ctrl+C untuk berhenti)
    python baca_ntag.py --sekali                 (baca satu chip lalu selesai)
    python baca_ntag.py --hex                    (tampilkan juga dump memori)
    python baca_ntag.py --log hasil_baca.csv     (catat tiap chip yang dibaca ke file CSV)
    python baca_ntag.py --port COM3

Persiapan (sama seperti baca_nfc.py yang sudah jalan):
    pip install pyserial adafruit-circuitpython-pn532 adafruit-blinka
    DIP switch modul PN532 = OFF-OFF (HSU), CP2102 terpasang sebagai COM3.

Program hanya MEMBACA, tidak pernah menulis ke chip.
"""
import argparse
import csv
import os
import re
import sys
from datetime import datetime

PORT_DEFAULT = "COM3"
BAUD = 115200
HALAMAN_AWAL = 4  # halaman pertama memori pengguna NTAG

# Byte ke-3 pada Capability Container -> (nama, jumlah halaman memori pengguna, halaman konfigurasi)
TIPE_NTAG = {
    0x12: ("NTAG213", 36, 41),
    0x3E: ("NTAG215", 126, 131),
    0x6D: ("NTAG216", 222, 227),
}
PREFIX_DEKODE = {0x00: "", 0x01: "http://www.", 0x02: "https://www.", 0x03: "http://",
                 0x04: "https://", 0x05: "tel:", 0x06: "mailto:"}
POLA_TOKEN = re.compile(r"^https?://[^/]+/([A-Za-z0-9]{8})/?$")


# ----------------------------------------------------------------------------
# Pembaca PN532 (hanya baca)
# ----------------------------------------------------------------------------
class PembacaPN532:
    def __init__(self, port):
        import serial  # diimpor di sini agar pesan error library tampil rapi
        from adafruit_pn532.uart import PN532_UART
        self.pn = PN532_UART(serial.Serial(port, BAUD, timeout=0.1), debug=False)
        self.pn.SAM_configuration()
        self._lepas = None  # UID yang harus diangkat dulu sebelum chip berikutnya dibaca

    def tunggu_chip(self):
        diperingatkan = False
        while True:
            uid = self.pn.read_passive_target(timeout=0.5)
            if not uid:
                self._lepas = None  # tidak ada chip: yang tadi sudah diangkat
                continue
            uid = bytes(uid)
            if uid == self._lepas:
                if not diperingatkan:
                    print("  (chip yang sama masih menempel, angkat dulu untuk membaca ulang)")
                    diperingatkan = True
                continue
            return uid

    def tandai(self, uid):
        self._lepas = uid

    def baca_halaman(self, n):
        try:
            d = self.pn.ntag2xx_read_block(n)
        except Exception:
            return None
        return None if d is None else bytes(d[:4])


# ----------------------------------------------------------------------------
# NDEF
# ----------------------------------------------------------------------------
def tlv_lengkap(buf):
    """True bila pesan NDEF (atau terminator) sudah terbaca utuh di buf."""
    i = 0
    while True:
        if i >= len(buf):
            return False
        t = buf[i]
        if t == 0x00:
            i += 1
            continue
        if t == 0xFE:
            return True
        if i + 1 >= len(buf):
            return False
        ln, mulai = buf[i + 1], i + 2
        if ln == 0xFF:
            if i + 3 >= len(buf):
                return False
            ln, mulai = (buf[i + 2] << 8) | buf[i + 3], i + 4
        akhir = mulai + ln
        if t == 0x03:
            return len(buf) >= akhir + 1  # sertakan byte terminator (0xFE) bila ada
        if len(buf) < akhir:
            return False
        i = akhir


def urai_tlv(mem):
    """Hasil: (pesan_bytes atau None, jumlah byte terpakai termasuk terminator)."""
    i = 0
    while i < len(mem):
        t = mem[i]
        if t == 0x00:
            i += 1
            continue
        if t == 0xFE:
            return None, i + 1
        if i + 1 >= len(mem):
            break
        ln, mulai = mem[i + 1], i + 2
        if ln == 0xFF:
            if i + 3 >= len(mem):
                break
            ln, mulai = (mem[i + 2] << 8) | mem[i + 3], i + 4
        if t == 0x03:
            return bytes(mem[mulai:mulai + ln]), min(mulai + ln + 1, len(mem))
        i = mulai + ln  # TLV lain (lock/memory control)
    return None, 0


def dekode_record(pesan):
    """Daftar (jenis, isi) untuk semua record di pesan NDEF."""
    hasil, i = [], 0
    try:
        while i < len(pesan):
            hdr, tlen = pesan[i], pesan[i + 1]
            tnf = hdr & 0x07
            if hdr & 0x10:
                plen, off = pesan[i + 2], i + 3
            else:
                plen, off = int.from_bytes(pesan[i + 2:i + 6], "big"), i + 6
            ilen = 0
            if hdr & 0x08:
                ilen, off = pesan[off], off + 1
            tipe = bytes(pesan[off:off + tlen])
            off += tlen + ilen
            payload = bytes(pesan[off:off + plen])
            i = off + plen
            if tnf == 1 and tipe == b"U":
                hasil.append(("URL", PREFIX_DEKODE.get(payload[0], "") + payload[1:].decode("utf-8", "replace")))
            elif tnf == 1 and tipe == b"T":
                n = payload[0] & 0x3F
                bahasa = payload[1:1 + n].decode("ascii", "replace")
                hasil.append(("Teks", '"%s" (bahasa: %s)' % (payload[1 + n:].decode("utf-8", "replace"), bahasa)))
            elif tnf == 1 and tipe == b"Sp":
                hasil.append(("Smart Poster", "%d byte" % len(payload)))
            elif tnf == 2:
                hasil.append(("MIME " + tipe.decode("ascii", "replace"), "%d byte" % len(payload)))
            else:
                hasil.append(("Record %r" % tipe, "%d byte" % len(payload)))
            if hdr & 0x40:  # ME: record terakhir
                break
    except (IndexError, ValueError):
        hasil.append(("Rusak", "data NDEF tidak bisa dibaca seluruhnya"))
    return hasil


# ----------------------------------------------------------------------------
# Membaca satu chip
# ----------------------------------------------------------------------------
def baca_ndef_area(reader, halaman_user):
    """Baca memori pengguna halaman demi halaman sampai pesan NDEF utuh (tidak perlu baca semuanya)."""
    buf = bytearray()
    for p in range(HALAMAN_AWAL, HALAMAN_AWAL + halaman_user):
        d = reader.baca_halaman(p)
        if d is None:
            raise IOError("gagal membaca halaman %d (chip mungkin diproteksi password)" % p)
        buf += d
        if tlv_lengkap(buf):
            break
    return bytes(buf)


def status_kunci(cc, halaman2):
    if cc[3] == 0x0F:
        return "TERKUNCI (read-only)"
    if halaman2 and (halaman2[2] or halaman2[3]):
        return "sebagian terkunci (bit kunci %02X %02X)" % (halaman2[2], halaman2[3])
    return "tidak terkunci"


def status_password(reader, halaman_cfg):
    cfg = reader.baca_halaman(halaman_cfg)
    if cfg is None:
        return "tidak bisa dibaca (mungkin diproteksi)"
    if cfg[3] == 0xFF:
        return "tidak aktif"
    return "AKTIF (mulai halaman %d)" % cfg[3]


def baca_chip(reader, uid, tampilkan_hex):
    """Cetak ringkasan chip. Hasil: dict untuk log."""
    info = {"uid": uid.hex().upper(), "tipe": "", "kunci": "", "jenis": "", "isi": ""}
    print("  UID               : %s (%d byte)" % (info["uid"], len(uid)))

    if len(uid) != 7:
        info["tipe"] = "bukan NTAG"
        print("  Tipe              : bukan NTAG (UID %d byte, kemungkinan MIFARE Classic atau kartu lain)" % len(uid))
        print("  Program ini hanya membaca chip NTAG213/215/216.")
        return info

    cc = reader.baca_halaman(3)
    if cc is None or cc[0] != 0xE1:
        info["tipe"] = "tidak dikenal"
        print("  Tipe              : tidak dikenali (Capability Container tidak valid, chip belum diformat NDEF?)")
        return info
    if cc[2] not in TIPE_NTAG:
        info["tipe"] = "NTAG lain"
        print("  Tipe              : NTAG tidak dikenal (kode memori 0x%02X, %d byte)" % (cc[2], cc[2] * 8))
        return info

    nama, halaman_user, halaman_cfg = TIPE_NTAG[cc[2]]
    halaman2 = reader.baca_halaman(2)
    info["tipe"] = nama
    info["kunci"] = status_kunci(cc, halaman2)
    print("  Tipe              : %s (memori pengguna %d byte)" % (nama, halaman_user * 4))
    print("  Status kunci      : %s" % info["kunci"])
    print("  Proteksi password : %s" % status_password(reader, halaman_cfg))

    try:
        mem = baca_ndef_area(reader, halaman_user)
    except IOError as e:
        info["jenis"] = "gagal"
        print("  Isi NDEF          : GAGAL dibaca: %s" % e)
        return info

    pesan, terpakai = urai_tlv(mem)
    if not pesan:
        info["jenis"] = "kosong"
        info["isi"] = ""
        print("  Isi NDEF          : (kosong)")
    else:
        rec = dekode_record(pesan)
        info["jenis"] = ", ".join(j for j, _ in rec)
        info["isi"] = " | ".join(v for _, v in rec)
        print("  Isi NDEF          : %d record, %d byte terpakai dari %d" % (len(rec), terpakai, halaman_user * 4))
        for n, (jenis, isi) in enumerate(rec, start=1):
            print("    [%d] %-8s: %s" % (n, jenis, isi))
            m = POLA_TOKEN.match(isi) if jenis == "URL" else None
            if m:
                print("        token  : %s" % m.group(1))

    if tampilkan_hex:
        print("  Dump memori (halaman : byte hex | ASCII)")
        for p in list(range(0, 4)) + list(range(HALAMAN_AWAL, HALAMAN_AWAL + (len(mem) + 3) // 4)):
            d = reader.baca_halaman(p)
            if d is None:
                print("    %03d : (tidak bisa dibaca)" % p)
                continue
            asci = "".join(chr(b) if 32 <= b < 127 else "." for b in d)
            print("    %03d : %s | %s" % (p, " ".join("%02X" % b for b in d), asci))
    return info


def catat(path, info):
    baru = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if baru:
            w.writerow(["waktu", "uid", "tipe", "status_kunci", "jenis_isi", "isi"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), info["uid"], info["tipe"],
                    info["kunci"], info["jenis"], info["isi"]])


def main():
    ap = argparse.ArgumentParser(description="Baca isi chip NTAG (213/215/216) dengan PN532 + CP2102.")
    ap.add_argument("--port", default=PORT_DEFAULT, help="port COM CP2102 (default: %s)" % PORT_DEFAULT)
    ap.add_argument("--sekali", action="store_true", help="baca satu chip lalu selesai")
    ap.add_argument("--hex", action="store_true", help="tampilkan juga dump memori (hex dan ASCII)")
    ap.add_argument("--log", metavar="FILE.csv", help="catat tiap chip yang dibaca ke file CSV")
    args = ap.parse_args()

    try:
        reader = PembacaPN532(args.port)
    except Exception as e:
        print("Gagal membuka PN532 di %s: %s" % (args.port, e))
        print("Periksa port COM, kabel TXD/RXD, DIP switch (OFF-OFF), dan tutup program lain yang memakai port itu.")
        return 1

    print("Program baca chip NTAG (PN532 via CP2102), port %s" % args.port)
    if not args.sekali:
        print("Tekan Ctrl+C untuk berhenti.")
    jumlah = 0
    try:
        while True:
            print("\nTempelkan chip ke modul...")
            uid = reader.tunggu_chip()
            jumlah += 1
            print("Chip #%d terdeteksi" % jumlah)
            info = baca_chip(reader, uid, args.hex)
            if args.log:
                catat(args.log, info)
            reader.tandai(uid)
            if args.sekali:
                break
    except KeyboardInterrupt:
        print("\nSelesai. %d chip dibaca." % jumlah)
    return 0


if __name__ == "__main__":
    sys.exit(main())
