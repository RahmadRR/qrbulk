"""Write chip URLs from the admin CSV to NTAG21x tags with a PN532 UART reader.

Install nfcpy with `py -m pip install nfcpy`, then run:
    py write_nfc.py kartu.csv --port COM5

Tap one tag per CSV row; remove it after writing to advance automatically.
The PN532 must be configured for UART mode. Existing NDEF content is preserved
unless --overwrite is supplied; unformatted tags require --format-tags.
"""

import argparse
import csv
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


URL_COLUMN = "url_chip_dan_qr"


def load_cards(csv_path: Path) -> list[tuple[str, str]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or "token" not in reader.fieldnames or URL_COLUMN not in reader.fieldnames:
            raise ValueError(f"CSV harus memiliki kolom token dan {URL_COLUMN}.")

        cards = []
        for line_number, row in enumerate(reader, start=2):
            token = (row.get("token") or "").strip()
            url = (row.get(URL_COLUMN) or "").strip()
            if not token and not url:
                continue
            if not token or not url:
                raise ValueError(f"Baris {line_number}: token atau URL chip kosong.")
            parsed = urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError(f"Baris {line_number}: URL tidak valid: {url}")
            cards.append((token, url))

    if not cards:
        raise ValueError("CSV tidak berisi token dengan URL chip.")
    return cards


def serial_device_path(port: str) -> str:
    match = re.fullmatch(r"(?:COM)?(\d+)", port.strip(), re.IGNORECASE)
    if not match:
        raise ValueError("Port harus berupa nomor atau nama COM Windows, misalnya COM5.")
    return f"com:{match.group(1)}:pn532"


def write_cards(cards: list[tuple[str, str]], port: str, overwrite: bool, format_tags: bool) -> int:
    try:
        import ndef
        import nfc
    except ImportError as error:
        raise RuntimeError("nfcpy belum terpasang. Jalankan: py -m pip install nfcpy") from error

    device_path = serial_device_path(port)
    written = 0
    already_written = 0
    skipped = 0
    failed = 0

    with nfc.ContactlessFrontend(device_path) as frontend:
        for index, (token, url) in enumerate(cards, start=1):
            print(f"\n[{index}/{len(cards)}] Token {token}")
            print(f"URL: {url}")
            print("Tempelkan chip. Angkat setelah selesai; program lanjut otomatis.")

            result = {"status": "failed"}

            def on_connect(tag):
                nonlocal result
                try:
                    tag_ndef = tag.ndef
                    if tag_ndef is None:
                        if not format_tags:
                            print("Tag belum berformat NDEF; lewati. Gunakan --format-tags untuk mengizinkan format.")
                            result["status"] = "skipped"
                            return True
                        if not tag.format():
                            print("Format NDEF gagal atau tidak didukung.")
                            result["status"] = "failed"
                            return True
                        tag_ndef = tag.ndef
                        if tag_ndef is None:
                            print("Tag tidak menyediakan area NDEF setelah diformat.")
                            result["status"] = "failed"
                            return True

                    if not tag_ndef.is_writeable:
                        print("Tag tidak dapat ditulis (mungkin terkunci).")
                        result["status"] = "skipped"
                        return True

                    records = [ndef.UriRecord(url)]
                    encoded_message = b"".join(ndef.message_encoder(records))
                    if len(encoded_message) > tag_ndef.capacity:
                        print(f"URL terlalu panjang: kapasitas {tag_ndef.capacity} byte.")
                        result["status"] = "failed"
                        return True

                    current_records = tag_ndef.records
                    if len(current_records) == 1 and getattr(current_records[0], "uri", None) == url:
                        print("Tag sudah berisi URL yang sama.")
                        result["status"] = "already"
                        return True
                    if current_records and not overwrite:
                        print("Tag sudah berisi data. Tidak ditimpa; gunakan --overwrite untuk mengizinkannya.")
                        result["status"] = "skipped"
                        return True

                    tag_ndef.records = records
                    if tag.ndef is None or tag.ndef.has_changed:
                        print("Verifikasi tulis gagal.")
                        result["status"] = "failed"
                    else:
                        print("URL berhasil ditulis dan diverifikasi.")
                        result["status"] = "written"
                except nfc.tag.TagCommandError as error:
                    print(f"Gagal membaca atau menulis tag: {error}")
                    result["status"] = "failed"
                return True

            frontend.connect(rdwr={"on-connect": on_connect})
            if result["status"] == "written":
                written += 1
            elif result["status"] == "already":
                already_written += 1
            elif result["status"] == "skipped":
                skipped += 1
            else:
                failed += 1

    print(
        f"\nSelesai. Ditulis: {written}, sudah sesuai: {already_written}, "
        f"dilewati: {skipped}, gagal: {failed}."
    )
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Tulis URL chip dari CSV admin ke tag NFC melalui PN532.")
    parser.add_argument("csv_file", type=Path, help="CSV hasil ekspor admin")
    parser.add_argument("--port", required=True, help="Port serial PN532, misalnya COM5")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Izinkan menimpa isi NDEF tag yang sudah memiliki record",
    )
    parser.add_argument(
        "--format-tags",
        action="store_true",
        help="Izinkan memformat tag yang belum memiliki area NDEF",
    )
    args = parser.parse_args()

    try:
        cards = load_cards(args.csv_file)
        return write_cards(cards, args.port, args.overwrite, args.format_tags)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nDihentikan.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
