import csv
import json
import os
import urllib.request
from http.server import HTTPServer, SimpleHTTPRequestHandler
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TRADE_HISTORY_FILE = os.path.join(BASE_DIR, "trade_history.csv")
METRICS_URL = "http://127.0.0.1:8000/metrics"

def get_metrics():
    capital = 10000.0
    open_positions = 0
    unrealized_pnl = 0.0
    is_online = False
    
    try:
        req = urllib.request.Request(METRICS_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=1.5) as response:
            content = response.read().decode('utf-8')
            is_online = True
            for line in content.splitlines():
                if line.startswith("atomic_live_capital "):
                    capital = float(line.split()[1])
                elif line.startswith("atomic_live_open_positions "):
                    open_positions = int(float(line.split()[1]))
                elif line.startswith("atomic_live_total_pnl "):
                    unrealized_pnl = float(line.split()[1])
    except Exception as e:
        is_online = False
        
    return {
        "capital": capital,
        "open_positions": open_positions,
        "unrealized_pnl": unrealized_pnl,
        "equity": capital + unrealized_pnl,
        "is_online": is_online
    }

def get_trade_history():
    trades = []
    if os.path.exists(TRADE_HISTORY_FILE):
        try:
            with open(TRADE_HISTORY_FILE, mode="r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    trades.append({
                        "timestamp": row.get("Timestamp", ""),
                        "symbol": row.get("Symbol", ""),
                        "direction": row.get("Direction", ""),
                        "size": row.get("Size", ""),
                        "entry_price": row.get("Entry_Price", ""),
                        "pnl": float(row.get("PnL", 0)),
                        "reason": row.get("Reason", "")
                    })
        except Exception:
            pass
            
    # Calculate stats
    total_trades = len(trades)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    realized_pnl = sum(t["pnl"] for t in trades)
    win_rate = (len(wins) / total_trades * 100) if total_trades > 0 else 0.0
    
    return {
        "trades": list(reversed(trades)), # newest first
        "total_trades": total_trades,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate": round(win_rate, 1),
        "realized_pnl": round(realized_pnl, 2)
    }

HTML_PAGE = """<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Atomic Trader — Canlı Gösterge Paneli</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        body {
            background: radial-gradient(circle at top right, #111827, #030712);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }
        .glass-card {
            background: rgba(17, 24, 39, 0.7);
            backdrop-filter: blur(12px);
            border: 1px solid rgba(255, 255, 255, 0.07);
        }
        .pulse-dot {
            animation: pulse-animation 2s infinite;
        }
        @keyframes pulse-animation {
            0% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7); }
            70% { transform: scale(1); box-shadow: 0 0 0 10px rgba(16, 185, 129, 0); }
            100% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }
        }
    </style>
</head>
<body class="text-gray-100 min-h-screen p-4 md:p-8">
    <div class="max-w-7xl mx-auto space-y-6">
        
        <!-- HEADER -->
        <header class="flex flex-col md:flex-row justify-between items-start md:items-center gap-4 glass-card p-6 rounded-2xl">
            <div class="flex items-center gap-3">
                <div class="w-12 h-12 rounded-xl bg-gradient-to-tr from-emerald-500 to-cyan-500 flex items-center justify-center shadow-lg shadow-emerald-500/20">
                    <i class="fa-solid fa-bolt-lightning text-2xl text-white"></i>
                </div>
                <div>
                    <h1 class="text-2xl font-bold tracking-tight text-white flex items-center gap-2">
                        Atomic Trader <span class="text-xs px-2.5 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-medium">CANLI BOT</span>
                    </h1>
                    <p class="text-xs text-gray-400">Crypto Risk & Execution Engine (MacBook Local Host)</p>
                </div>
            </div>
            <div class="flex items-center gap-4">
                <div id="status-badge" class="flex items-center gap-2 px-3.5 py-1.5 rounded-full glass-card text-xs font-medium">
                    <span class="w-2.5 h-2.5 rounded-full bg-emerald-500 pulse-dot"></span>
                    <span id="status-text" class="text-emerald-400">Bağlantı Aktif</span>
                </div>
                <div class="text-right text-xs text-gray-400">
                    <div>Son Güncelleme: <span id="last-update" class="font-mono text-gray-200">--:--:--</span></div>
                    <div class="text-[11px] text-gray-500">2 saniyede bir otomatik yenilenir</div>
                </div>
            </div>
        </header>

        <!-- STATS GRID -->
        <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5">
            
            <!-- Net Portfolio Value -->
            <div class="glass-card p-6 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center text-gray-400 mb-2">
                    <span class="text-xs font-semibold uppercase tracking-wider">Toplam Portföy Değeri</span>
                    <i class="fa-solid fa-wallet text-emerald-400/80"></i>
                </div>
                <div class="text-3xl font-extrabold tracking-tight text-white font-mono" id="val-equity">$10,000.00</div>
                <div class="mt-2 text-xs flex items-center gap-1.5 text-gray-400">
                    <span>Nakit Kasa:</span>
                    <span class="font-mono font-medium text-gray-200" id="val-capital">$10,000.00</span>
                </div>
            </div>

            <!-- Unrealized PnL -->
            <div class="glass-card p-6 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center text-gray-400 mb-2">
                    <span class="text-xs font-semibold uppercase tracking-wider">Açık Kâr / Zarar (Floating)</span>
                    <i class="fa-solid fa-chart-line text-cyan-400/80"></i>
                </div>
                <div class="text-3xl font-extrabold tracking-tight font-mono text-emerald-400" id="val-unrealized">+$0.00</div>
                <div class="mt-2 text-xs flex items-center gap-1.5 text-gray-400">
                    <span id="open-pos-badge" class="px-2 py-0.5 rounded bg-blue-500/10 text-blue-400 border border-blue-500/20 font-medium">3 Pozisyon Açık</span>
                    <span class="text-gray-500">TP/SL bekleniyor</span>
                </div>
            </div>

            <!-- Realized PnL -->
            <div class="glass-card p-6 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center text-gray-400 mb-2">
                    <span class="text-xs font-semibold uppercase tracking-wider">Kapanmış Net Kâr</span>
                    <i class="fa-solid fa-scale-balanced text-purple-400/80"></i>
                </div>
                <div class="text-3xl font-extrabold tracking-tight font-mono" id="val-realized">$0.00</div>
                <div class="mt-2 text-xs flex items-center gap-1.5 text-gray-400">
                    <span>Kapanan:</span>
                    <span class="font-mono font-medium text-gray-200" id="val-trades-count">0 İşlem</span>
                </div>
            </div>

            <!-- Win Rate -->
            <div class="glass-card p-6 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center text-gray-400 mb-2">
                    <span class="text-xs font-semibold uppercase tracking-wider">Başarı Oranı (Win Rate)</span>
                    <i class="fa-solid fa-bullseye text-amber-400/80"></i>
                </div>
                <div class="text-3xl font-extrabold tracking-tight font-mono text-white" id="val-winrate">%0.0</div>
                <div class="mt-2 text-xs flex items-center gap-2 text-gray-400 font-mono">
                    <span class="text-emerald-400 font-medium"><i class="fa-solid fa-check mr-1"></i><span id="val-win-count">0</span> TP</span>
                    <span class="text-gray-600">•</span>
                    <span class="text-rose-400 font-medium"><i class="fa-solid fa-xmark mr-1"></i><span id="val-loss-count">0</span> SL</span>
                </div>
            </div>

        </div>

        <!-- MAIN CONTENT: CHART & TRADE TABLE -->
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
            
            <!-- Performance Chart -->
            <div class="glass-card p-6 rounded-2xl lg:col-span-1 flex flex-col justify-between">
                <div>
                    <h2 class="text-sm font-semibold uppercase tracking-wider text-gray-400 mb-4 flex items-center gap-2">
                        <i class="fa-solid fa-chart-pie text-emerald-400"></i> İşlem Sonuçları Dağılımı
                    </h2>
                    <div class="h-56 relative flex items-center justify-center">
                        <canvas id="tradesChart"></canvas>
                    </div>
                </div>
                <div class="mt-4 p-4 rounded-xl bg-gray-900/50 border border-gray-800 text-xs space-y-2">
                    <div class="flex justify-between text-gray-400">
                        <span>Hedef Kâr (TP):</span>
                        <span class="text-emerald-400 font-mono font-medium">+%5.0</span>
                    </div>
                    <div class="flex justify-between text-gray-400">
                        <span>Zarar Kes (SL):</span>
                        <span class="text-rose-400 font-mono font-medium">-%2.0</span>
                    </div>
                    <div class="flex justify-between text-gray-400">
                        <span>Risk/Ödül Oranı (R:R):</span>
                        <span class="text-cyan-400 font-mono font-medium">1 : 2.5</span>
                    </div>
                </div>
            </div>

            <!-- Trades Table -->
            <div class="glass-card p-6 rounded-2xl lg:col-span-2 flex flex-col">
                <div class="flex justify-between items-center mb-4">
                    <h2 class="text-sm font-semibold uppercase tracking-wider text-gray-400 flex items-center gap-2">
                        <i class="fa-solid fa-list-check text-blue-400"></i> Kapanan İşlem Geçmişi
                    </h2>
                    <span class="text-xs text-gray-500 font-mono" id="trade-table-badge">Son İşlemler</span>
                </div>
                <div class="overflow-x-auto flex-1">
                    <table class="w-full text-left text-xs text-gray-300">
                        <thead class="uppercase bg-gray-900/60 text-gray-400 font-semibold border-b border-gray-800">
                            <tr>
                                <th class="p-3">Tarih</th>
                                <th class="p-3">Sembol</th>
                                <th class="p-3">Yön</th>
                                <th class="p-3">Giriş</th>
                                <th class="p-3">Sonuç</th>
                                <th class="p-3 text-right">Net PnL</th>
                            </tr>
                        </thead>
                        <tbody id="trades-tbody" class="divide-y divide-gray-800/60 font-mono">
                            <!-- Injected by JS -->
                            <tr>
                                <td colspan="6" class="text-center p-6 text-gray-500">İşlem geçmişi yükleniyor...</td>
                            </tr>
                        </tbody>
                    </table>
                </div>
            </div>

        </div>

    </div>

    <script>
        let chartInstance = null;

        function initChart() {
            const ctx = document.getElementById('tradesChart').getContext('2d');
            chartInstance = new Chart(ctx, {
                type: 'doughnut',
                data: {
                    labels: ['Kâr (TP)', 'Zarar (SL)'],
                    datasets: [{
                        data: [0, 0],
                        backgroundColor: ['#10b981', '#f43f5e'],
                        borderColor: '#111827',
                        borderWidth: 3
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: { color: '#9ca3af', font: { size: 12 } }
                        }
                    },
                    cutout: '70%'
                }
            });
        }

        async function updateDashboard() {
            try {
                const res = await fetch('/api/data');
                const data = await res.json();
                
                const metrics = data.metrics;
                const history = data.history;

                // Status
                const badge = document.getElementById('status-badge');
                const stText = document.getElementById('status-text');
                if (metrics.is_online) {
                    stText.innerText = "Bot Çevrimiçi";
                    stText.className = "text-emerald-400";
                } else {
                    stText.innerText = "Bağlantı Bekleniyor";
                    stText.className = "text-amber-400";
                }
                
                // Timestamp
                document.getElementById('last-update').innerText = new Date().toLocaleTimeString('tr-TR');

                // Values
                document.getElementById('val-equity').innerText = '$' + metrics.equity.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                document.getElementById('val-capital').innerText = '$' + metrics.capital.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                
                // Unrealized PnL
                const unElem = document.getElementById('val-unrealized');
                const unSign = metrics.unrealized_pnl >= 0 ? '+' : '';
                unElem.innerText = unSign + '$' + metrics.unrealized_pnl.toFixed(2);
                unElem.className = "text-3xl font-extrabold tracking-tight font-mono " + (metrics.unrealized_pnl >= 0 ? "text-emerald-400" : "text-rose-400");
                
                document.getElementById('open-pos-badge').innerText = metrics.open_positions + " Pozisyon Açık";

                // Realized PnL
                const reElem = document.getElementById('val-realized');
                const reSign = history.realized_pnl >= 0 ? '+' : '';
                reElem.innerText = reSign + '$' + history.realized_pnl.toFixed(2);
                reElem.className = "text-3xl font-extrabold tracking-tight font-mono " + (history.realized_pnl >= 0 ? "text-emerald-400" : "text-rose-400");
                
                document.getElementById('val-trades-count').innerText = history.total_trades + " İşlem";
                
                // Win rate
                document.getElementById('val-winrate').innerText = '%' + history.win_rate;
                document.getElementById('val-win-count').innerText = history.win_count;
                document.getElementById('val-loss-count').innerText = history.loss_count;

                // Update Chart
                if (chartInstance) {
                    chartInstance.data.datasets[0].data = [history.win_count, history.loss_count];
                    chartInstance.update();
                }

                // Table
                const tbody = document.getElementById('trades-tbody');
                if (history.trades.length === 0) {
                    tbody.innerHTML = '<tr><td colspan="6" class="text-center p-6 text-gray-500">Henüz kapanmış bir işlem yok.</td></tr>';
                } else {
                    tbody.innerHTML = history.trades.map(t => {
                        const isWin = t.pnl > 0;
                        const pnlColor = isWin ? 'text-emerald-400' : 'text-rose-400';
                        const badgeBg = isWin ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' : 'bg-rose-500/10 text-rose-400 border border-rose-500/20';
                        const dirBadge = t.direction === 'LONG' ? 'text-cyan-400 bg-cyan-500/10 border-cyan-500/20' : 'text-amber-400 bg-amber-500/10 border-amber-500/20';
                        
                        return `
                            <tr class="hover:bg-gray-800/40 transition">
                                <td class="p-3 text-gray-400">${t.timestamp}</td>
                                <td class="p-3 font-bold text-white">${t.symbol}</td>
                                <td class="p-3"><span class="px-2 py-0.5 rounded border text-[11px] font-semibold ${dirBadge}">${t.direction}</span></td>
                                <td class="p-3 text-gray-300">$${parseFloat(t.entry_price).toFixed(2)}</td>
                                <td class="p-3"><span class="px-2 py-0.5 rounded text-[11px] font-semibold ${badgeBg}">${t.reason}</span></td>
                                <td class="p-3 text-right font-bold ${pnlColor}">${t.pnl >= 0 ? '+' : ''}$${t.pnl.toFixed(2)}</td>
                            </tr>
                        `;
                    }).join('');
                }

            } catch (err) {
                console.error("Güncelleme hatası:", err);
            }
        }

        window.addEventListener('DOMContentLoaded', () => {
            initChart();
            updateDashboard();
            setInterval(updateDashboard, 2000);
        });
    </script>
</body>
</html>
"""

class DashboardHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/data":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            data = {
                "metrics": get_metrics(),
                "history": get_trade_history()
            }
            self.wfile.write(json.dumps(data).encode("utf-8"))
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode("utf-8"))

    def log_message(self, format, *args):
        # Suppress standard logging to keep terminal quiet
        return

def run(port=8080):
    server_address = ('127.0.0.1', port)  # localhost only
    httpd = HTTPServer(server_address, DashboardHandler)
    print(f"[+] Atomic Trader Web Dashboard başlatıldı: http://localhost:{port}")
    httpd.serve_forever()

if __name__ == "__main__":
    port = 8080
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    run(port)
