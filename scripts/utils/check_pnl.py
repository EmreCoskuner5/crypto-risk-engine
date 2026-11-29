import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from dotenv import load_dotenv
from atomic_trader.exchange.bybit_client import BybitClient

load_dotenv()


def check():
    client = BybitClient()
    if not client.has_credentials:
        print("BYBIT_API_KEY / BYBIT_API_SECRET .env içinde bulunamadı")
        sys.exit(1)

    positions = client.get_positions()
    total_unrealized_pnl = 0.0
    print("-" * 50)
    for p in positions:
        total_unrealized_pnl += p["unrealized_pnl"]
        print(f"💰 {p['symbol']} | Yön: {p['direction']} | Miktar: {p['qty']} | "
              f"Giriş: ${p['entry_price']} | Kâr/Zarar: {p['unrealized_pnl']:.2f} USDT")

    if not positions:
        print("Şu anda açık pozisyonunuz bulunmuyor.")
    else:
        print("-" * 50)
        print(f"Toplam Açık Pozisyon Sayısı: {len(positions)}")
        print(f"Toplam Anlık (Unrealized) PnL: {total_unrealized_pnl:.2f} USDT")


if __name__ == "__main__":
    check()
