#!/usr/bin/env python3
"""
Reddit Sentiment Z-Score Backtest
---------------------------------
Signal: Tägliche Posts+Comments → Z-Score (expanding window, gesamte Historie)
Entry: Z-Score > Threshold an Tag t → Long am Open von t+1
Exit: Close von t+1
Teste Z-Score Thresholds: -2, -1, 0, 1, 2, 3
Output: Eine Heatmap mit Sharpe, CAGR, MaxDD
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
OUTPUT_DIR = "/Users/youssef/Desktop/Rami/Backtest"

THRESHOLDS = [-2, -1, 0, 1, 2, 3]


def load_daily_counts():
    daily = defaultdict(int)
    sub_path = os.path.join(RESULTS_DIR, "submissions")
    com_path = os.path.join(RESULTS_DIR, "comments")

    for fname in os.listdir(sub_path):
        if not fname.endswith(".json"):
            continue
        with open(os.path.join(sub_path, fname)) as f:
            for p in json.load(f):
                dt = datetime.utcfromtimestamp(p["created_utc"]).strftime("%Y-%m-%d")
                daily[dt] += 1

    for fname in os.listdir(com_path):
        if not fname.endswith(".json"):
            continue
        with open(os.path.join(com_path, fname)) as f:
            for c in json.load(f):
                dt = datetime.utcfromtimestamp(c["created_utc"]).strftime("%Y-%m-%d")
                daily[dt] += 1

    return dict(daily)


def load_prices():
    prices = {}
    with open(PRICE_FILE) as f:
        for row in csv.DictReader(f):
            date = row["Date"][:10]
            prices[date] = {
                "open": float(row["Open"]),
                "close": float(row["Close"]),
            }
    return prices


def compute_zscore_expanding(daily_counts, all_dates):
    counts = np.array([daily_counts.get(d, 0) for d in all_dates], dtype=float)
    zscores = {}
    for i in range(1, len(all_dates)):
        history = counts[:i + 1]
        mean = history.mean()
        std = history.std()
        if std > 0:
            z = (counts[i] - mean) / std
        else:
            z = 0.0
        zscores[all_dates[i]] = z
    return zscores


def run_backtest(zscores, prices, threshold):
    sorted_dates = sorted(prices.keys())
    date_to_idx = {d: i for i, d in enumerate(sorted_dates)}

    trades = []
    equity = [1.0]

    for date in sorted(zscores.keys()):
        z = zscores[date]
        if z <= threshold:
            continue
        if date not in date_to_idx:
            continue
        idx = date_to_idx[date]
        if idx + 1 >= len(sorted_dates):
            continue

        next_date = sorted_dates[idx + 1]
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


def create_heatmap(results, output_dir):
    metrics = ["sharpe", "cagr", "max_dd", "trades", "win_rate"]
    labels = ["Sharpe", "CAGR (%)", "MaxDD (%)", "Trades", "Win Rate (%)"]
    thresholds = [r["threshold"] for r in results]

    matrix = np.zeros((len(metrics), len(thresholds)))
    for j, r in enumerate(results):
        for i, m in enumerate(metrics):
            matrix[i, j] = r["metrics"][m]

    # Normalisierte Matrix für Farbgebung (jede Zeile separat normalisiert)
    norm_matrix = np.zeros_like(matrix)
    for i in range(len(metrics)):
        row = matrix[i]
        rmin, rmax = row.min(), row.max()
        if rmax - rmin > 0:
            norm_matrix[i] = (row - rmin) / (rmax - rmin)
        else:
            norm_matrix[i] = 0.5
    # MaxDD invertieren (weniger negativ = besser = grüner)
    norm_matrix[2] = 1 - norm_matrix[2]

    fig, ax = plt.subplots(figsize=(12, 5))
    im = ax.imshow(norm_matrix, cmap="RdYlGn", aspect="auto", vmin=0, vmax=1)

    ax.set_xticks(range(len(thresholds)))
    ax.set_xticklabels([f"z > {t}" for t in thresholds], fontsize=12)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=12)

    for i in range(len(metrics)):
        for j in range(len(thresholds)):
            val = matrix[i, j]
            fmt = ".0f" if metrics[i] == "trades" else ".1f" if metrics[i] == "win_rate" else ".2f"
            ax.text(j, i, f"{val:{fmt}}", ha="center", va="center",
                    color="black", fontsize=11, fontweight="bold")

    ax.set_title("Reddit Sentiment Z-Score → Shopify Backtest", fontsize=14, fontweight="bold", pad=15)
    ax.set_xlabel("Z-Score Threshold", fontsize=12)
    plt.tight_layout()
    plt.savefig(os.path.join(output_dir, "heatmap.png"), dpi=150)
    plt.close()


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    print("Lade Reddit-Daten...")
    daily_counts = load_daily_counts()
    print(f"  {len(daily_counts)} Tage, Durchschnitt: {np.mean(list(daily_counts.values())):.1f}/Tag")

    print("Lade Shopify-Preise...")
    prices = load_prices()
    print(f"  {len(prices)} Handelstage")

    all_dates_set = set(daily_counts.keys()) | set(prices.keys())
    current = datetime.strptime(min(all_dates_set), "%Y-%m-%d")
    end = datetime.strptime(max(all_dates_set), "%Y-%m-%d")
    all_dates = []
    while current <= end:
        all_dates.append(current.strftime("%Y-%m-%d"))
        current += timedelta(days=1)

    print(f"\nBerechne Z-Scores (expanding window)...")
    zscores = compute_zscore_expanding(daily_counts, all_dates)

    results = []
    print(f"\nBacktests:\n")
    for threshold in THRESHOLDS:
        trades, equity = run_backtest(zscores, prices, threshold)
        metrics = calc_metrics(trades, equity)
        results.append({"threshold": threshold, "metrics": metrics})

        print(f"  z>{threshold:+d} | Trades={metrics['trades']:3d} | "
              f"Sharpe={metrics['sharpe']:+.2f} | CAGR={metrics['cagr']:+.2f}% | "
              f"MaxDD={metrics['max_dd']:.2f}% | WinRate={metrics['win_rate']:.1f}%")

    create_heatmap(results, OUTPUT_DIR)
    print(f"\n  heatmap.png erstellt")

    output = [{"zscore_threshold": r["threshold"], **r["metrics"]} for r in results]
    with open(os.path.join(OUTPUT_DIR, "backtest_results.json"), "w") as f:
        json.dump(output, f, indent=2)


if __name__ == "__main__":
    main()
