"""
Bybit API anahtarlarını .env dosyasına güvenli şekilde yazar.

Kullanım:
    venv/bin/python scripts/utils/set_bybit_keys.py

Anahtarlar ekranda görünmeden sorulur (yapıştırınca hiçbir şey görünmemesi normaldir),
.env dosyasındaki BYBIT_API_KEY / BYBIT_API_SECRET satırları güncellenir,
ardından bağlantı test edilir.
"""
import os
import sys
from getpass import getpass

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ENV_PATH = os.path.join(ROOT, ".env")
sys.path.insert(0, ROOT)


def _update_env(values: dict[str, str]) -> None:
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()

    remaining = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            lines[i] = f"{key}={remaining.pop(key)}"
    lines.extend(f"{k}={v}" for k, v in remaining.items())

    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(ENV_PATH, 0o600)


def main() -> None:
    print("Bybit Demo Trading API anahtarlarını gir (yapıştırınca ekranda görünmez, Enter'a bas).")
    api_key = getpass("API Key: ").strip()
    api_secret = getpass("API Secret: ").strip()
    if not api_key or not api_secret:
        print("[!] Anahtar veya secret boş — hiçbir şey değiştirilmedi.")
        sys.exit(1)

    _update_env({"BYBIT_API_KEY": api_key, "BYBIT_API_SECRET": api_secret})
    print(f"[✓] .env güncellendi (key {len(api_key)} karakter, secret {len(api_secret)} karakter).")

    from atomic_trader.exchange.bybit_client import BybitClient
    from dotenv import load_dotenv
    load_dotenv(ENV_PATH, override=True)
    client = BybitClient()
    print(f"[+] Bağlantı test ediliyor ({client.base_url})...")
    try:
        balance = client.get_usdt_balance()
        print(f"[✓] Bağlantı başarılı! Demo USDT bakiyesi: ${balance or 0:,.2f}")
    except Exception as e:
        print(f"[!] Bağlantı başarısız: {e}")
        print("    Anahtarın Bybit'te 'Demo Trading' modundayken oluşturulduğundan emin ol.")


if __name__ == "__main__":
    main()
