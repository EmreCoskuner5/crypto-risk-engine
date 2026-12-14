"""CLI for Atomic Trader — paper trading and live data aggregation."""
import asyncio
import logging
import sys

from colorama import Fore, Style, init as colorama_init

colorama_init(autoreset=True)


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)-8s %(name)s — %(message)s"
    logging.basicConfig(level=level, format=fmt, datefmt="%H:%M:%S")
    # Quiet down noisy libraries
    for lib in ("websockets", "aiohttp", "urllib3", "asyncio"):
        logging.getLogger(lib).setLevel(logging.WARNING)


def _print_banner() -> None:
    print(f"""
{Fore.CYAN}╔══════════════════════════════════════════════╗
║  {Fore.WHITE}⚡  ATOMIC TRADER  ⚡{Fore.CYAN}                      ║
║  {Fore.YELLOW}Real-Time Multi-Source Data Aggregator{Fore.CYAN}      ║
╚══════════════════════════════════════════════╝{Style.RESET_ALL}
""")


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_live_data(verbose: bool = False) -> None:
    """
    Start the live data aggregator.
    Pulls from: Binance WS, Bybit WS, Bybit 1h klines, CoinGlass REST, Yahoo Finance.
    """
    _setup_logging(verbose)
    _print_banner()

    from atomic_trader.data.aggregator import build_default_aggregator

    print(f"{Fore.GREEN}[+] Starting all data sources...{Style.RESET_ALL}")
    print(f"{Fore.YELLOW}    Press Ctrl+C to stop.\n{Style.RESET_ALL}")

    agg = build_default_aggregator()

    try:
        asyncio.run(agg.run())
    except KeyboardInterrupt:
        print(f"\n{Fore.YELLOW}[!] Stopped by user.{Style.RESET_ALL}")


def cmd_live_data_watch(verbose: bool = False) -> None:
    """
    Live data + pretty-print latest feature snapshot every 10 seconds.
    """
    _setup_logging(verbose)
    _print_banner()

    from atomic_trader.data.aggregator import build_default_aggregator

    agg = build_default_aggregator()

    async def _watch_loop() -> None:
        watch_task = asyncio.create_task(_print_snapshot(agg))
        agg_task = asyncio.create_task(agg.run())
        await asyncio.gather(watch_task, agg_task)

    async def _print_snapshot(agg_ref) -> None:
        import pandas as pd
        pd.set_option("display.max_columns", 20)
        pd.set_option("display.width", 120)
        pd.set_option("display.float_format", "{:.6f}".format)

        await asyncio.sleep(10)  # warm-up
        while True:
            df = agg_ref.store.summary()
            print(f"\n{Fore.CYAN}{'─' * 80}")
            print(f"  📊 Feature Snapshot — {__import__('datetime').datetime.now().strftime('%H:%M:%S')}")
            print(f"{'─' * 80}{Style.RESET_ALL}")
            if df.empty:
                print(f"{Fore.YELLOW}  No data yet...{Style.RESET_ALL}")
            else:
                print(df.to_string())
            print()
            await asyncio.sleep(10)

    try:
        asyncio.run(_watch_loop())
    except KeyboardInterrupt:
        print(f"\n{Fore.YELLOW}[!] Stopped by user.{Style.RESET_ALL}")


def cmd_paper_trade(interval: int = 10, verbose: bool = False) -> None:
    """Run paper trading asynchronously with real-time data."""
    _setup_logging(verbose)
    _print_banner()
    
    from atomic_trader.data.aggregator import build_default_aggregator
    from atomic_trader.paper_trader import AsyncPaperTrader
    
    agg = build_default_aggregator()
    pt = AsyncPaperTrader(aggregator=agg, interval=interval)
    
    try:
        asyncio.run(pt.start())
    except KeyboardInterrupt:
        print(f"\n{Fore.YELLOW}[!] Stopped by user.{Style.RESET_ALL}")


from atomic_trader.paper_trader import AsyncPaperTrader
from atomic_trader.live_trader import AsyncLiveTrader
from atomic_trader.data.aggregator import build_default_aggregator


def cmd_live_trade(interval: int = 10, verbose: bool = False, strategy: str = "trend") -> None:
    """Start live trading engine on Bybit (Demo Trading by default).

    strategy "trend" is the once-a-day 30-day trend rule; "intraday" is the
    earlier 1h-signal engine, kept for comparison."""
    if strategy not in ("trend", "intraday"):
        print(f"{Fore.RED}Unknown strategy: {strategy} (use trend or intraday){Style.RESET_ALL}")
        raise SystemExit(1)
    _setup_logging(verbose)
    import os
    from dotenv import load_dotenv
    load_dotenv()
    if os.getenv("PAPER_MODE", "false").lower() == "true":
        print(f"{Fore.MAGENTA}[PAPER] PAPER_MODE=true — no orders will be sent; starting paper trader instead.{Style.RESET_ALL}")
        cmd_paper_trade(interval=interval, verbose=verbose)
        return
    from atomic_trader.core.single_instance import AlreadyRunningError, SingleInstanceLock
    lock = SingleInstanceLock()
    try:
        lock.acquire()
    except AlreadyRunningError as e:
        print(f"{Fore.RED}[!] Bot zaten çalışıyor (PID {e.pid or '?'}). İkinci bir bot başlatılmadı.{Style.RESET_ALL}")
        print(f"{Fore.YELLOW}    Önce çalışan botu durdur (onun terminalinde Ctrl+C), sonra tekrar dene.{Style.RESET_ALL}")
        raise SystemExit(1)

    print(f"{Fore.CYAN}[+] Initializing Live Trading Engine (strategy={strategy}, interval={interval}s){Style.RESET_ALL}")

    try:
        if strategy == "trend":
            from atomic_trader.trend_trader import TrendTrader
            TrendTrader(interval=interval).run()
        else:
            agg = build_default_aggregator()
            lt = AsyncLiveTrader(aggregator=agg, interval=interval)
            asyncio.run(lt.start())
    except KeyboardInterrupt:
        print(f"\n{Fore.YELLOW}[!] Stopped by user.{Style.RESET_ALL}")
    finally:
        lock.release()


def cmd_test_alpaca(symbol: str = "AAPL", verbose: bool = False) -> None:
    """Test Yahoo Finance data connection for a given symbol."""
    _setup_logging(verbose)
    import yfinance as yf
    print(f"{Fore.GREEN}[+] Fetching {symbol} from Yahoo Finance...{Style.RESET_ALL}")
    t = yf.Ticker(symbol)
    hist = t.history(period="5d", interval="1h")
    if hist.empty:
        print(f"{Fore.RED}[!] No data returned for {symbol}{Style.RESET_ALL}")
    else:
        print(hist.tail(5).to_string())
        print(f"{Fore.GREEN}[✓] Connection OK — {len(hist)} rows{Style.RESET_ALL}")


def cmd_test_bybit(verbose: bool = False) -> None:
    """Test Bybit API credentials (Demo Trading by default)."""
    _setup_logging(verbose)
    from dotenv import load_dotenv
    from atomic_trader.exchange.bybit_client import BybitClient
    load_dotenv()

    client = BybitClient()
    if not client.has_credentials:
        print(f"{Fore.RED}[!] Error: BYBIT_API_KEY or BYBIT_API_SECRET not found in .env{Style.RESET_ALL}")
        return

    print(f"{Fore.CYAN}[+] Connecting to Bybit ({client.base_url})...{Style.RESET_ALL}")
    try:
        balance = client.get_usdt_balance()
        positions = client.get_positions()
        print(f"{Fore.GREEN}[✓] Connection Successful!{Style.RESET_ALL}")
        print(f"{Fore.YELLOW}[+] USDT Balance: ${balance or 0:,.2f} | Open positions: {len(positions)}{Style.RESET_ALL}")
    except Exception as e:
        print(f"{Fore.RED}[!] Connection Failed: {e}{Style.RESET_ALL}")


def cmd_backtest(months: int = 12, symbol: str = "BTCUSDT", verbose: bool = False) -> None:
    """Run institutional backtest on Bybit 1h klines matching live signal confirmations."""
    _setup_logging(verbose)
    from atomic_trader.backtest.engine import run_benchmark
    print(f"{Fore.CYAN}[+] Running {months}-Month Backtest on {symbol} (1h timeframe)...{Style.RESET_ALL}")
    run_benchmark(months=months, symbol=symbol)

# ── Entry Point ───────────────────────────────────────────────────────────────

COMMANDS = {
    "live-data":       (cmd_live_data,       "Start real-time data aggregator (all sources)"),
    "live-data-watch": (cmd_live_data_watch, "Live data + pretty-print feature snapshot every 10s"),
    "paper-trade":     (cmd_paper_trade,     "Legacy paper trading loop"),
    "live-trade":      (cmd_live_trade,      "Start live trading on Bybit (Demo by default)"),
    "test-alpaca":     (cmd_test_alpaca,     "Test Yahoo Finance connection"),
    "test-bybit":      (cmd_test_bybit,      "Test Bybit API credentials"),
    "backtest":        (cmd_backtest,        "Run 6-12 month backtest on Bybit 1h klines"),
}


def main() -> None:
    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help"):
        print(f"\n{Fore.CYAN}Atomic Trader CLI{Style.RESET_ALL}\n")
        print("Usage: python -m atomic_trader.cli <command> [options]\n")
        print("Commands:")
        for cmd, (_, desc) in COMMANDS.items():
            print(f"  {Fore.GREEN}{cmd:<20}{Style.RESET_ALL} {desc}")
        print(f"\nAdd {Fore.YELLOW}--verbose{Style.RESET_ALL} to any command for debug logs.\n")
        return

    command = args[0]
    verbose = "--verbose" in args or "-v" in args

    if command not in COMMANDS:
        print(f"{Fore.RED}Unknown command: {command}{Style.RESET_ALL}")
        sys.exit(1)

    fn, _ = COMMANDS[command]

    # Simple arg parsing
    if command == "live-data":
        fn(verbose=verbose)
    elif command == "live-data-watch":
        fn(verbose=verbose)
    elif command == "paper-trade":
        interval = 60
        for arg in args[1:]:
            if arg.startswith("--interval="):
                interval = int(arg.split("=")[1].rstrip(","))
        fn(interval=interval, verbose=verbose)
    elif command == "live-trade":
        interval = 60
        strategy = "trend"
        for arg in args[1:]:
            if arg.startswith("--interval="):
                interval = int(arg.split("=")[1])
            elif arg.startswith("--strategy="):
                strategy = arg.split("=")[1]
        fn(interval=interval, verbose=verbose, strategy=strategy)
    elif command == "test-alpaca":
        symbol = args[1] if len(args) > 1 and not args[1].startswith("-") else "AAPL"
        fn(symbol=symbol, verbose=verbose)
    elif command == "test-bybit":
        fn(verbose=verbose)
    elif command == "backtest":
        months = 12
        symbol = "BTCUSDT"
        for arg in args[1:]:
            if arg.startswith("--months="):
                months = int(arg.split("=")[1])
            elif arg.startswith("--symbol="):
                symbol = arg.split("=")[1]
        fn(months=months, symbol=symbol, verbose=verbose)


if __name__ == "__main__":
    main()
