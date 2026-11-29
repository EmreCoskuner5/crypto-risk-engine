"""
Review live (demo) trading performance over an observation window.

Sources:
  * Bybit /v5/position/closed-pnl  - authoritative realised PnL, net of fees
  * data/journal/trades.jsonl      - entry signal context + MAE/MFE per trade

Usage:
    venv/bin/python scripts/analysis/live_review.py --since 2026-11-29
    venv/bin/python scripts/analysis/live_review.py --since 2026-11-29 --out docs/performance/live-review.md

Read-only: it never places or modifies orders.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from atomic_trader.journal import DEFAULT_JOURNAL_PATH  # noqa: E402

SL_PCT, TP_PCT = 0.02, 0.05  # current fixed bracket (1R = 2%)


# ── statistics ────────────────────────────────────────────────────────────────

def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def bootstrap_mean_ci(xs: list[float], sims: int = 5000, seed: int = 7) -> tuple[float, float]:
    if len(xs) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(xs, k=len(xs))) / len(xs) for _ in range(sims))
    return (means[int(0.025 * sims)], means[int(0.975 * sims)])


def max_drawdown(pnls: list[float]) -> float:
    peak = cum = dd = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    return dd


def summarise(pnls: list[float]) -> dict:
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    avg_win = gross_win / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0
    return {
        "trades": n,
        "wins": len(wins),
        "win_rate": len(wins) / n if n else 0.0,
        "win_rate_ci95": wilson_ci(len(wins), n),
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "payoff": avg_win / avg_loss if avg_loss else float("inf"),
        "breakeven_win_rate": avg_loss / (avg_win + avg_loss) if (avg_win + avg_loss) else float("nan"),
        "profit_factor": gross_win / gross_loss if gross_loss else float("inf"),
        "expectancy": sum(pnls) / n if n else 0.0,
        "expectancy_ci95": bootstrap_mean_ci(pnls),
        "total": sum(pnls),
        "max_drawdown": max_drawdown(pnls),
    }


# ── data loading ──────────────────────────────────────────────────────────────

def load_journal(path: Path, since_ts: float) -> tuple[dict, dict]:
    """Return (entries by trade_id, aggregated exits by trade_id)."""
    entries, exits = {}, defaultdict(lambda: {"qty": 0.0, "pnl_est": 0.0, "mae_pct": 0.0,
                                              "mfe_pct": 0.0, "reasons": [], "holding_sec": None})
    if not path.exists():
        return entries, {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("ts", 0) < since_ts:
            continue
        tid = row.get("trade_id")
        if row["event"] == "entry":
            entries[tid] = row
        elif row["event"] == "exit" and tid:
            e = exits[tid]
            e["symbol"], e["direction"] = row.get("symbol"), row.get("direction")
            e["entry_price"] = row.get("entry_price")
            e["qty"] += row.get("qty") or 0
            e["pnl_est"] += row.get("pnl_est") or 0
            e["mae_pct"] = min(e["mae_pct"], row.get("mae_pct") or 0)
            e["mfe_pct"] = max(e["mfe_pct"], row.get("mfe_pct") or 0)
            e["reasons"].append(row.get("reason"))
            e["last_ts"] = row["ts"]
            if row.get("holding_sec") is not None:
                e["holding_sec"] = row["holding_sec"]
            e["loaded_from_exchange"] = row.get("loaded_from_exchange", False)
    return entries, dict(exits)


def bybit_round_trips(rows: list[dict]) -> list[dict]:
    """Merge partial closes of the same position (same symbol, side, entry price)."""
    trips: dict[tuple, dict] = {}
    for r in rows:
        key = (r["symbol"], r["side"], round(r["entry_price"], 8))
        t = trips.setdefault(key, {"symbol": r["symbol"],
                                   "direction": "LONG" if r["side"] == "Sell" else "SHORT",
                                   "entry_price": r["entry_price"], "qty": 0.0, "net_pnl": 0.0,
                                   "fees": 0.0, "closes": 0, "first_ms": r["updated_ms"]})
        t["qty"] += r["qty"]
        t["net_pnl"] += r["closed_pnl"]
        t["fees"] += r["open_fee"] + r["close_fee"]
        t["closes"] += 1
        t["last_ms"] = r["updated_ms"]
    return sorted(trips.values(), key=lambda t: t["last_ms"])


def match_journal(trip: dict, exits: dict) -> dict | None:
    best, best_gap = None, 1e9
    for tid, e in exits.items():
        if e.get("symbol") != trip["symbol"] or e.get("direction") != trip["direction"] or not e.get("entry_price"):
            continue
        gap = abs(e["entry_price"] - trip["entry_price"]) / trip["entry_price"]
        if gap < 0.002 and gap < best_gap:
            best, best_gap = tid, gap
    return best


# ── report ────────────────────────────────────────────────────────────────────

def fmt_money(v: float) -> str:
    return f"-${abs(v):,.2f}" if v < 0 else f"${v:,.2f}"


def table(groups: dict[str, list[float]]) -> list[str]:
    out = ["| Group | Trades | Win rate | Avg PnL | Total |", "|---|---:|---:|---:|---:|"]
    for g, p in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        s = summarise(p)
        out.append(f"| {g} | {s['trades']} | {s['win_rate']:.0%} | {fmt_money(s['expectancy'])} | {fmt_money(s['total'])} |")
    return out


def build_report(trips: list[dict], entries: dict, exits: dict, since: datetime, until: datetime,
                 source: str) -> str:
    pnls = [t["pnl"] for t in trips]
    s = summarise(pnls)
    lines = [f"# Live demo review: {since:%Y-%m-%d} → {until:%Y-%m-%d}", "",
             f"Source of PnL: **{source}**. Trades = round trips (partial closes merged).", ""]
    if not trips:
        lines.append("No closed trades in this window.")
        return "\n".join(lines)

    lo, hi = s["win_rate_ci95"]
    elo, ehi = s["expectancy_ci95"]
    fees = sum(t.get("fees", 0) for t in trips)
    gross = sum(abs(t["pnl"]) for t in trips)
    lines += [
        "## Headline", "",
        "| Metric | Value |", "|---|---:|",
        f"| Closed trades | {s['trades']} |",
        f"| Win rate | {s['win_rate']:.1%} (95% CI {lo:.0%}–{hi:.0%}) |",
        f"| Break-even win rate (observed payoff) | {s['breakeven_win_rate']:.1%} |",
        f"| Avg win / avg loss | {fmt_money(s['avg_win'])} / {fmt_money(-s['avg_loss'])} (payoff {s['payoff']:.2f}) |",
        f"| Profit factor | {s['profit_factor']:.2f} |",
        f"| Expectancy per trade | {fmt_money(s['expectancy'])} (95% CI {fmt_money(elo)} – {fmt_money(ehi)}) |",
        f"| Net PnL | {fmt_money(s['total'])} |",
        f"| Max drawdown (closed trades) | {fmt_money(s['max_drawdown'])} |",
    ]
    if fees:
        lines.append(f"| Fees paid | {fmt_money(fees)} ({fees / gross:.0%} of absolute PnL) |")
    lines.append("")

    lines += ["## By symbol", ""] + table(_group(trips, lambda t: t["symbol"])) + [""]
    lines += ["## By direction", ""] + table(_group(trips, lambda t: t["direction"])) + [""]
    lines += ["## By exit reason", ""] + table(_group(trips, lambda t: t.get("exit_reason", "unknown"))) + [""]

    with_ctx = [t for t in trips if t.get("regime")]
    if with_ctx:
        lines += ["## By regime at entry", ""] + table(_group(with_ctx, lambda t: t["regime"])) + [""]

    with_ex = [t for t in trips if t.get("mfe_pct") is not None]
    if with_ex:
        winners = [t for t in with_ex if t["pnl"] > 0]
        losers = [t for t in with_ex if t["pnl"] <= 0]
        reached_1r = sum(1 for t in with_ex if t["mfe_pct"] >= SL_PCT)
        losers_1r = sum(1 for t in losers if t["mfe_pct"] >= SL_PCT)
        avg = lambda xs: sum(xs) / len(xs) if xs else float("nan")  # noqa: E731
        lines += [
            "## Excursions (how price moved while trades were open)", "",
            "| Metric | Value |", "|---|---:|",
            f"| Trades with excursion data | {len(with_ex)} |",
            f"| Avg MFE (best unrealised move) | {avg([t['mfe_pct'] for t in with_ex]):+.2%} |",
            f"| Avg MAE (worst unrealised move) | {avg([t['mae_pct'] for t in with_ex]):+.2%} |",
            f"| Winners' avg MAE (heat taken before winning) | {avg([t['mae_pct'] for t in winners]):+.2%} |",
            f"| Losers' avg MFE (profit seen before losing) | {avg([t['mfe_pct'] for t in losers]):+.2%} |",
            f"| Trades that reached +1R ({SL_PCT:.0%}) | {reached_1r}/{len(with_ex)} |",
            f"| …of which still closed at a loss | {losers_1r} |",
            f"| Median holding time | {_median_hours(with_ex)} |",
            "",
        ]
    return "\n".join(lines)


def _group(trips, key) -> dict[str, list[float]]:
    g = defaultdict(list)
    for t in trips:
        g[key(t)].append(t["pnl"])
    return dict(g)


def _median_hours(trips) -> str:
    hs = sorted(t["holding_sec"] / 3600 for t in trips if t.get("holding_sec"))
    if not hs:
        return "n/a"
    return f"{hs[len(hs) // 2]:.1f} h"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", required=True, help="start date (YYYY-MM-DD, UTC)")
    ap.add_argument("--until", help="end date (YYYY-MM-DD, UTC); default now")
    ap.add_argument("--journal", default=str(DEFAULT_JOURNAL_PATH))
    ap.add_argument("--out", help="write markdown report here as well")
    ap.add_argument("--no-exchange", action="store_true", help="use the journal only (no Bybit call)")
    args = ap.parse_args()

    since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
    until = (datetime.fromisoformat(args.until).replace(tzinfo=timezone.utc)
             if args.until else datetime.now(timezone.utc))
    entries, exits = load_journal(Path(args.journal), since.timestamp())

    trips, source = [], "journal estimate (before fees)"
    if not args.no_exchange:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        from atomic_trader.exchange.bybit_client import BybitClient
        client = BybitClient()
        if client.environment.startswith("MAINNET"):
            print("[!] Connected to MAINNET; this review only reads data, continuing.")
        rows = client.get_closed_pnl(int(since.timestamp() * 1000), int(until.timestamp() * 1000))
        for t in bybit_round_trips(rows):
            t["pnl"] = t["net_pnl"]
            tid = match_journal(t, exits)
            if tid:
                e = exits[tid]
                t.update(mae_pct=e["mae_pct"], mfe_pct=e["mfe_pct"], holding_sec=e["holding_sec"],
                         exit_reason=e["reasons"][-1])
                if tid in entries:
                    t["regime"] = entries[tid].get("regime")
            trips.append(t)
        source = f"Bybit closed-PnL, net of fees ({client.environment})"
    else:
        for tid, e in exits.items():
            trips.append({"symbol": e["symbol"], "direction": e["direction"], "pnl": e["pnl_est"],
                          "mae_pct": e["mae_pct"], "mfe_pct": e["mfe_pct"], "holding_sec": e["holding_sec"],
                          "exit_reason": e["reasons"][-1],
                          "regime": entries.get(tid, {}).get("regime")})

    report = build_report(trips, entries, exits, since, until, source)
    print(report)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report + "\n", encoding="utf-8")
        print(f"\n[✓] written to {args.out}")


if __name__ == "__main__":
    main()
