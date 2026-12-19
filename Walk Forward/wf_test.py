#!/usr/bin/env python3
"""
Walk-Forward Test — Z-Score Optimierung
----------------------------------------
Pro Fenster:
  1. In-Sample: Teste alle Thresholds (-2,-1,0,1,2,3), wähle besten (Sharpe)
  2. Out-of-Sample: Wende gewählten Threshold an
Heatmap mit Kennzahlen + gewähltem Threshold pro OOS-Fenster.
"""

import json
import os
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
from collections import defaultdict

RESULTS_DIR = "/Users/youssef/Desktop/Rami/Daten/results"
PRICE_FILE = "/Users/youssef/Desktop/Rami/Daten/shopify_preise.csv"
OUTPUT_DIR = "/Users/youssef/Desktop/Rami/Walk Forward"

THRESHOLDS = [-2, -1, 0, 1, 2, 3]

# Expanding IS, 4-Monats OOS
FOLDS = [
    {"name": "Q1 2016", "is_start": "2015-06-01", "is_end": "2015-12-31", "oos_start": "2016-01-01", "oos_end": "2016-04-30"},
    {"name": "Q2 2016", "is_start": "2015-06-01", "is_end": "2016-04-30", "oos_start": "2016-05-01", "oos_end": "2016-08-31"},
    {"name": "Q3 2016", "is_start": "2015-06-01", "is_end": "2016-08-31", "oos_start": "2016-09-01", "oos_end": "2016-12-31"},
    {"name": "Q1 2017", "is_start": "2015-06-01", "is_end": "2016-12-31", "oos_start": "2017-01-01", "oos_end": "2017-04-30"},
]


def load_daily_counts():
    daily = defaultdict(int)
    for subdir in ["submissions", "comments"]:
        path = os.path.join(RESULTS_DIR, subdir)
        for fname in os.listdir(path):
            if not fname.endswith(".json"):
                continue
            with open(os.path.join(path, fname)) as f:
                for item in json.load(f):
                    dt = datetime.utcfromtimestamp(item["created_utc"]).strftime("%Y-%m-%d")
                    daily[dt] += 1
    return dict(daily)


def load_prices():
    prices = {}
    with open(PRICE_FILE) as f:
        for row in csv.DictReader(f):
            date = row["Date"][:10]
            prices[date] = {"open": float(row["Open"]), "close": float(row["Close"])}
    return prices


def get_all_dates(start, end):
    dates = []
    current = datetime.strptime(start, "%Y-%m-%d")
    end_dt = datetime.strptime(end, "%Y-%m-%d")
    while current <= end_dt:
        dates.append(current.strftime("%Y-%m-%d"))
        current += timedelta(days=1)
    return dates


def compute_zscore_expanding(daily_counts, all_dates):
    counts = np.array([daily_counts.get(d, 0) for d in all_dates], dtype=float)
    zscores = {}
    for i in range(1, len(all_dates)):
        history = counts[:i + 1]
        mean = history.mean()
        std = history.std()
        if std > 0:
            zscores[all_dates[i]] = (counts[i] - mean) / std
        else:
            zscores[all_dates[i]] = 0.0
    return zscores


def run_backtest_period(zscores, prices, threshold, start, end):
    all_price_dates = sorted(prices.keys())
    date_to_idx = {d: i for i, d in enumerate(all_price_dates)}

    trades = []
    equity = [1.0]

    for date in sorted(zscores.keys()):
        if date < start or date > end:
            continue
        z = zscores[date]
        if z <= threshold:
            continue
        if date not in date_to_idx:
            continue
        idx = date_to_idx[date]
        if idx + 1 >= len(all_price_dates):
            continue
        next_date = all_price_dates[idx + 1]
        if next_date > end:
            continue

        p = prices[next_date]
        ret = (p["close"] - p["open"]) / p["open"]
        trades.append({"signal_date": date, "trade_date": next_date, "z_score": z, "return": ret})
        equity.append(equity[-1] * (1 + ret))

    return trades, equity


def calc_metrics(trades, equity):
    if not trades:
        return {"sharpe": 0, "cagr": 0, "max_dd": 0, "trades": 0, "win_rate": 0}

    returns = np.array([t["return"] for t in trades])
    sharpe = (returns.mean() / returns.std()) * np.sqrt(252) if returns.std() > 0 else 0

    total_return = equity[-1] / equity[0]
    days = (datetime.strptime(trades[-1]["trade_date"], "%Y-%m-%d") -
            datetime.strptime(trades[0]["trade_date"], "%Y-%m-%d")).days
    cagr = (total_return ** (365.0 / days)) - 1 if days > 0 else 0

    eq = np.array(equity)
    peak = np.maximum.accumulate(eq)
    max_dd = ((eq - peak) / peak).min()
    win_rate = (returns > 0).sum() / len(returns)

    return {
        "sharpe": round(sharpe, 2),
        "cagr": round(cagr * 100, 2),
        "max_dd": round(max_dd * 100, 2),
        "trades": len(trades),
        "win_rate": round(win_rate * 100, 1),
    }


def optimize_threshold(zscores, prices, start, end):
    best_threshold = 0
    best_sharpe = -999
    for t in THRESHOLDS:
        trades, equity = run_backtest_period(zscores, prices, t, start, end)
        metrics = calc_metrics(trades, equity)
        if metrics["sharpe"] > best_sharpe and metrics["trades"] >= 3:
            best_sharpe = metrics["sharpe"]
            best_threshold = t
    return best_threshold, best_sharpe


def create_heatmap(fold_results, output_dir):
    metrics = ["chosen_z", "sharpe", "cagr", "max_dd", "trades", "win_rate"]
    labels = ["IS Threshold", "Sharpe", "CAGR (%)", "MaxDD (%)", "Trades", "Win Rate (%)"]
    fold_names = [r["name"] for r in fold_results]

    matrix = np.zeros((len(metrics), len(fold_names)))
    for j, r in enumerate(fold_results):
        matrix[0, j] = r["chosen_z"]
        for i, m in enumerate(metrics[1:], 1):
            matrix[i, j] = r["oos_metrics"][m]

    # Normalisierung pro Zeile
    norm_matrix = np.zeros_like(matrix)
    for i in range(len(metrics)):
        row = matrix[i]
        rmin, rmax = row.min(), row.max()
        if rmax - rmin > 0:
            norm_matrix[i] = (row - rmin) / (rmax - rmin)
        else:
            norm_matrix[i] = 0.5
    norm_matrix[3] = 1 - norm_matrix[3]  # MaxDD invertieren

    fig, ax = plt.subplots(figsize=(12, 6))
    im = ax.imshow(norm_matrix, cmap="RdYlGn", aspect="auto", vmin=0, vmax=1)

    ax.set_xticks(range(len(fold_names)))
    ax.set_xticklabels(fold_names, fontsize=12)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=12)

    for i in range(len(metrics)):
        for j in range(len(fold_names)):
            val = matrix[i, j]
            if metrics[i] == "chosen_z":
                txt = f"z > {int(val)}"
            elif metrics[i] == "trades":
                txt = f"{val:.0f}"
            elif metrics[i] == "win_rate":
                txt = f"{val:.1f}"
            else:
                txt = f"{val:.2f}"
            ax.text(j, i, txt, ha="center", va="center",
                    color="black", fontsize=11, fontweight="bold")

    ax.set_title("Walk-Forward Test — IS-Optimierung → OOS-Validierung", fontsize=14, fontweight="bold", pad=15)
    ax.set_xlabel("Walk-Forward Fenster", fontsize=12)
    plt.tight_layout()
    plt.savefig(os.path.join(output_dir, "wf_heatmap.png"), dpi=150)
    plt.close()


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    print("Lade Daten...")
    daily_counts = load_daily_counts()
    prices = load_prices()

    min_date = min(set(daily_counts.keys()) | set(prices.keys()))
    max_date = max(set(daily_counts.keys()) | set(prices.keys()))
    all_dates = get_all_dates(min_date, max_date)

    print(f"  {len(daily_counts)} Tage Reddit, {len(prices)} Handelstage Shopify")

    zscores = compute_zscore_expanding(daily_counts, all_dates)

    fold_results = []

    print(f"\nWalk-Forward ({len(FOLDS)} Fenster):\n")

    for fold in FOLDS:
        name = fold["name"]

        # IS: Optimiere Threshold
        best_z, is_sharpe = optimize_threshold(zscores, prices, fold["is_start"], fold["is_end"])
        print(f"  {name}")
        print(f"    IS ({fold['is_start']} → {fold['is_end']}): Bester Threshold = z > {best_z} (Sharpe {is_sharpe:.2f})")

        # OOS: Teste mit optimiertem Threshold
        trades, equity = run_backtest_period(zscores, prices, best_z, fold["oos_start"], fold["oos_end"])
        oos_metrics = calc_metrics(trades, equity)

        print(f"    OOS ({fold['oos_start']} → {fold['oos_end']}): "
              f"Trades={oos_metrics['trades']} | Sharpe={oos_metrics['sharpe']:+.2f} | "
              f"CAGR={oos_metrics['cagr']:+.2f}% | MaxDD={oos_metrics['max_dd']:.2f}% | "
              f"WinRate={oos_metrics['win_rate']:.1f}%")

        fold_results.append({
            "name": name,
            "is_period": f"{fold['is_start']} → {fold['is_end']}",
            "oos_period": f"{fold['oos_start']} → {fold['oos_end']}",
            "chosen_z": best_z,
            "is_sharpe": is_sharpe,
            "oos_metrics": oos_metrics,
        })

    create_heatmap(fold_results, OUTPUT_DIR)
    print(f"\n  wf_heatmap.png erstellt")

    with open(os.path.join(OUTPUT_DIR, "wf_results.json"), "w") as f:
        json.dump(fold_results, f, indent=2, default=str)


if __name__ == "__main__":
    main()
