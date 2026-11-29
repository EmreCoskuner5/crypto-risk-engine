"""
Render README charts from docs/performance/report.json.

Each chart is written twice (light + dark) so the README can switch with
<picture> / prefers-color-scheme. Needs matplotlib (not a runtime dependency):

    pip install matplotlib
    python scripts/analysis/make_charts.py
"""
from __future__ import annotations

import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DOCS = os.path.join(ROOT, "docs", "performance")

# Validated categorical slots 1-2 (blue, orange) on GitHub's light/dark surfaces.
THEMES = {
    "light": {"surface": "#ffffff", "text": "#0b0b0b", "text2": "#52514e", "muted": "#8a8984",
              "grid": "#e8e7e3", "s1": "#2a78d6", "s2": "#eb6834", "neutral": "#b9b8b2"},
    "dark": {"surface": "#0d1117", "text": "#f0efec", "text2": "#c3c2b7", "muted": "#8b8a85",
             "grid": "#2a2d33", "s1": "#3987e5", "s2": "#d95926", "neutral": "#55575c"},
}


def money(v, sign=True):
    s = f"${abs(v):,.0f}"
    if v < 0:
        return "-" + s
    return ("+" + s) if sign and v > 0 else s


def style(ax, t, ygrid=True):
    ax.set_facecolor(t["surface"])
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(t["grid"])
    ax.tick_params(colors=t["text2"], labelsize=9, length=0)
    if ygrid:
        ax.grid(axis="y", color=t["grid"], linewidth=0.8)
    ax.set_axisbelow(True)


def new_fig(t, w, h, ncols=1):
    fig, axes = plt.subplots(1, ncols, figsize=(w, h), dpi=160, facecolor=t["surface"])
    return fig, np.atleast_1d(axes)


def save(fig, name, mode):
    fig.savefig(os.path.join(DOCS, f"{name}-{mode}.png"), facecolor=fig.get_facecolor(),
                bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


def title(fig, t, text, sub):
    fig.text(0.01, 1.06, text, color=t["text"], fontsize=13, fontweight="bold", ha="left")
    fig.text(0.01, 0.995, sub, color=t["text2"], fontsize=9.5, ha="left")


def equity_chart(report, t, mode):
    fig, axes = new_fig(t, 12, 3.6, 3)
    for ax, s in zip(axes, report["symbols"]):
        style(ax, t)
        eq = pd.DataFrame(s["equity"], columns=["d", "v"]).assign(d=lambda x: pd.to_datetime(x.d))
        bh = pd.DataFrame(s["buy_hold_equity"], columns=["d", "v"]).assign(d=lambda x: pd.to_datetime(x.d))
        ax.axhline(10000, color=t["muted"], linewidth=0.9, linestyle=(0, (3, 3)))
        ax.plot(bh.d, bh.v, color=t["s2"], linewidth=2)
        ax.plot(eq.d, eq.v, color=t["s1"], linewidth=2)
        # direct end labels (text ink, colored marker carries identity)
        for df, col, lbl in ((eq, t["s1"], "Strategy"), (bh, t["s2"], "Buy & hold")):
            ax.plot(df.d.iloc[-1], df.v.iloc[-1], "o", color=col, markersize=5,
                    markeredgecolor=t["surface"], markeredgewidth=1.5)
        r = s["realistic_costs"]["return_pct"]
        b = s["buy_hold_return_pct"]
        ax.set_title(f"{s['symbol'][:-4]}   strategy {r:+.0f}%  ·  hold {b:+.0f}%",
                     color=t["text"], fontsize=10.5, loc="left", pad=8)
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b '%y"))
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"${v/1000:.0f}k"))
        ax.set_ylim(0, max(eq.v.max(), bh.v.max()) * 1.12)
    handles = [plt.Line2D([], [], color=t["s1"], linewidth=2.5, label="Strategy (realistic costs)"),
               plt.Line2D([], [], color=t["s2"], linewidth=2.5, label="Buy & hold"),
               plt.Line2D([], [], color=t["muted"], linewidth=1, linestyle=(0, (3, 3)), label="Starting capital")]
    fig.legend(handles=handles, loc="upper right", bbox_to_anchor=(1.0, 1.1), ncol=3, frameon=False,
               labelcolor=t["text2"], fontsize=9)
    title(fig, t, "12-month backtest: equity vs buy & hold",
          f"$10k start · 1h Bybit klines {report['symbols'][0]['period'][0]} → {report['symbols'][0]['period'][1]} · 0.055% fee + 0.05% slippage per side")
    fig.tight_layout()
    save(fig, "equity", mode)


def winrate_chart(report, t, mode):
    rows = [(s["symbol"][:-4] + " backtest", s["realistic_costs"]) for s in report["symbols"]]
    live = report.get("live_demo")
    if live:
        rows.append(("Live demo log", live))
    fig, axes = new_fig(t, 9, 0.62 * len(rows) + 1.1)
    ax = axes[0]
    style(ax, t, ygrid=False)
    ax.grid(axis="x", color=t["grid"], linewidth=0.8)
    be = report["symbols"][0]["realistic_costs"]["breakeven_win_rate"]
    ax.axvline(be * 100, color=t["text2"], linewidth=1.2, linestyle=(0, (4, 3)))
    ax.text(be * 100 + 0.6, len(rows) - 0.45, f"break-even {be:.1%}\n(2% SL / 5% TP after costs)",
            color=t["text2"], fontsize=8.5, va="top")
    for i, (label, r) in enumerate(reversed(rows)):
        lo, hi = r["win_rate_ci95"]
        ax.plot([lo * 100, hi * 100], [i, i], color=t["s1"], linewidth=2, solid_capstyle="round")
        ax.plot(r["win_rate"] * 100, i, "o", color=t["s1"], markersize=8,
                markeredgecolor=t["surface"], markeredgewidth=2)
        ax.text(56, i, f"{r['win_rate']:.1%}", color=t["text"], fontsize=9.5, va="center",
                ha="right", fontweight="bold")
        ax.text(57, i, f"n={r['trades']}", color=t["text2"], fontsize=9, va="center")
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([lbl for lbl, _ in reversed(rows)], color=t["text"], fontsize=9.5)
    ax.set_xlim(0, 62)
    ax.set_xticks(range(0, 51, 10))
    ax.set_ylim(-0.6, len(rows) - 0.3)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    title(fig, t, "Win rate vs. break-even", "Dot = observed win rate · bar = 95% Wilson confidence interval")
    fig.tight_layout()
    save(fig, "winrate", mode)


def montecarlo_chart(report, t, mode):
    fig, axes = new_fig(t, 12, 3.2, 3)
    for ax, s in zip(axes, report["symbols"]):
        style(ax, t)
        rnd = np.array(s["random_entry"]["returns"])
        strat = s["realistic_costs"]["return_pct"]
        bins = np.linspace(min(rnd.min(), strat) - 3, max(rnd.max(), strat) + 3, 26)
        ax.hist(rnd, bins=bins, color=t["neutral"], edgecolor=t["surface"], linewidth=2)
        ax.axvline(strat, color=t["s2"], linewidth=2.2)
        pct = s["random_entry"]["strategy_percentile"]
        ymax = ax.get_ylim()[1]
        ax.text(strat, ymax * 0.97, f" strategy {strat:+.0f}%\n beats {pct:.0%} of random",
                color=t["text"], fontsize=8.5, va="top",
                ha="left" if strat < np.median(rnd) + 8 else "right",
                bbox=dict(facecolor=t["surface"], edgecolor="none", pad=1.5, alpha=0.9))
        ax.set_title(f"{s['symbol'][:-4]}", color=t["text"], fontsize=10.5, loc="left", pad=8)
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
        ax.set_yticks([])
    handles = [matplotlib.patches.Patch(color=t["neutral"], label=f"Random entries ({report['symbols'][0]['random_entry']['sims']} runs)"),
               plt.Line2D([], [], color=t["s2"], linewidth=2.5, label="Strategy")]
    fig.legend(handles=handles, loc="upper right", bbox_to_anchor=(1.0, 1.1), ncol=2, frameon=False,
               labelcolor=t["text2"], fontsize=9)
    title(fig, t, "Is the signal better than a coin flip?",
          "12-month return of random entries using identical sizing, SL/TP, fees and trade frequency")
    fig.tight_layout()
    save(fig, "montecarlo", mode)


def live_chart(report, t, mode):
    live = report.get("live_demo")
    if not live:
        return
    cum = [0.0] + [c for _, c in live["cumulative"]]
    x = np.arange(len(cum))
    fig, axes = new_fig(t, 9, 3.0)
    ax = axes[0]
    style(ax, t)
    ax.axhline(0, color=t["muted"], linewidth=0.9)
    ax.step(x, cum, where="post", color=t["s1"], linewidth=2)
    ax.plot(x[-1], cum[-1], "o", color=t["s1"], markersize=6, markeredgecolor=t["surface"], markeredgewidth=1.5)
    ax.text(x[-1] + 0.3, cum[-1], money(cum[-1]), color=t["text"], fontsize=9, va="center")
    ax.axvspan(0, 6, color=t["grid"], alpha=0.6, linewidth=0)
    ax.text(3, max(cum) + 40, f"first 6 trades: {money(live['first_6_trades_pnl'])}",
            color=t["text2"], fontsize=8.5, ha="center")
    ax.set_xlim(0, len(cum) + 1.5)
    ax.set_ylim(min(cum) - 80, max(cum) + 110)
    ax.set_xlabel("trade #", color=t["text2"], fontsize=9)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: money(v, sign=False)))
    ax.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(2))
    title(fig, t, "Live demo trading: cumulative PnL",
          f"{live['trades']} closed trades on Bybit demo, {live['period'][0]} → {live['period'][1]} · "
          f"{live['wins']} wins / {live['trades'] - live['wins']} losses")
    fig.tight_layout()
    save(fig, "live", mode)


def main():
    with open(os.path.join(DOCS, "report.json")) as f:
        report = json.load(f)
    plt.rcParams["font.family"] = ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"]
    for mode, t in THEMES.items():
        equity_chart(report, t, mode)
        winrate_chart(report, t, mode)
        montecarlo_chart(report, t, mode)
        live_chart(report, t, mode)
    print("charts written to docs/performance/")


if __name__ == "__main__":
    main()
