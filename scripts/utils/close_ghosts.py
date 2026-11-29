import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from colorama import Fore, Style, init
from dotenv import load_dotenv
from atomic_trader.exchange.bybit_client import BybitClient

init(autoreset=True)
load_dotenv()


def close_all():
    client = BybitClient()
    if not client.has_credentials:
        print(f"{Fore.RED}BYBIT_API_KEY / BYBIT_API_SECRET .env içinde bulunamadı{Style.RESET_ALL}")
        sys.exit(1)

    print(f"{Fore.CYAN}Borsadaki tüm açık pozisyonlar aranıyor ({client.base_url})...{Style.RESET_ALL}")
    closed_count = 0
    for p in client.get_positions():
        close_direction = "SHORT" if p["direction"] == "LONG" else "LONG"
        print(f"Kapatılıyor: {p['symbol']} ({p['direction']}, Miktar: {p['qty']})")
        try:
            order_id = client.market_order(p["symbol"], close_direction, p["qty"], reduce_only=True)
            print(f"{Fore.GREEN}[✓] Başarıyla kapatıldı! Emir ID: {order_id}{Style.RESET_ALL}")
            closed_count += 1
        except Exception as e:
            print(f"{Fore.RED}[X] Kapatma başarısız: {e}{Style.RESET_ALL}")

    if closed_count == 0:
        print("Açık pozisyon bulunamadı.")
    else:
        print(f"{Fore.GREEN}Toplam {closed_count} pozisyon başarıyla kapatıldı!{Style.RESET_ALL}")


if __name__ == "__main__":
    close_all()
