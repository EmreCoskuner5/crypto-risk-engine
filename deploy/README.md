# Running the bot on a server

A laptop sleeps, runs out of battery and goes to class. The bot should not. These
files move it to a small always-on Linux server (tested target: Ubuntu 24.04,
1 vCPU / 1 GB RAM; the bot itself uses ~110 MB and ~3% CPU).

**Pick a region in Europe** (e.g. DigitalOcean FRA1, Azure Germany West Central).
Bybit and Binance refuse requests from US IP addresses.

| File | What it does |
|---|---|
| `setup_server.sh` | One-time server setup: `bot` user, repo, virtualenv, firewall, systemd service |
| `crypto-bot.service` | systemd unit: starts on boot, restarts 15 s after any crash |
| `remote.sh` | Run from your Mac: `status`, `logs`, `restart`, `update`, `pull-data`, `migrate` |

## 1. Create the server

1. Make an SSH key on your Mac if you do not have one (`ls ~/.ssh/id_ed25519.pub`):
   `ssh-keygen -t ed25519`
2. Create an Ubuntu 24.04 server in a European region and add the contents of
   `~/.ssh/id_ed25519.pub` as its SSH key.

## 2. Set it up (once)

```bash
ssh <admin-user>@<server-ip>   # root on DigitalOcean/Hetzner, azureuser on Azure
curl -fsSL https://raw.githubusercontent.com/EmreCoskuner5/crypto-risk-engine/main/deploy/setup_server.sh | sudo bash
exit
```

The script gives the `bot` user the same SSH keys you just logged in with, so
everything after this step uses `bot@<server-ip>`.

## 3. Move the bot over

Stop the bot on the Mac first: two copies would trade the same account. Then:

```bash
deploy/remote.sh <server-ip> migrate
```

This copies `.env` (only if it points at Bybit **demo**), `.risk_state.json`,
`trade_history.csv` and the trade journal, then starts the service. Open positions
and paused/halted state carry over.

## 4. Day to day

```bash
deploy/remote.sh <server-ip> status     # running? balance, positions, pause state
deploy/remote.sh <server-ip> logs       # recent output
deploy/remote.sh <server-ip> update     # after merging a change on GitHub
deploy/remote.sh <server-ip> pull-data  # copy journal + trades to data/server/ for analysis
```

For the review script, point it at the copied journal:
`venv/bin/python scripts/analysis/live_review.py --since 2026-11-30 --journal data/server/journal/trades.jsonl`
