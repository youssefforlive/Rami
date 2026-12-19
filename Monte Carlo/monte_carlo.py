#!/usr/bin/env python3
"""
Monte Carlo Simulation — basierend auf WF OOS-Trades
-----------------------------------------------------
1. Alle OOS-Trades aus dem Walk-Forward sammeln
2. Verteilung fitten (Erwartungswert, Std, Skewness, Kurtosis)
3. 10.000 Simulationen mit resampled Returns
4. Alle Equity-Kurven plotten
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
from scipy import stats

RESULTS_DIR = "/Users/youssef/Desktop/Rami/Daten/results"
PRICE_FILE = "/Users/youssef/Desktop/Rami/Daten/shopify_preise.csv"
OUTPUT_DIR = "/Users/youssef/Desktop/Rami/Monte Carlo"

THRESHOLD = 2
N_SIMULATIONS = 10000

FOLDS = [
    {"oos_start": "2016-01-01", "oos_end": "2016-04-30"},
    {"oos_start": "2016-05-01", "oos_end": "2016-08-31"},
    {"oos_start": "2016-09-01", "oos_end": "2016-12-31"},
    {"oos_start": "2017-01-01", "oos_end": "2017-04-30"},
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


def compute_zscore_expanding(daily_counts, all_dates):
    counts = np.array([daily_counts.get(d, 0) for d in all_dates], dtype=float)
    zscores = {}
    for i in range(1, len(all_dates)):
        history = counts[:i + 1]
        mean = history.mean()
        std = history.std()
        if std > 0:
            zscores[all_dates[i]] = (counts[i] - mean) / std
    return zscores


def get_oos_trades(zscores, prices, threshold, start, end):
    all_price_dates = sorted(prices.keys())
    date_to_idx = {d: i for i, d in enumerate(all_price_dates)}
    trades = []

    for date in sorted(zscores.keys()):
        if date < start or date > end:
            continue
        if zscores[date] <= threshold:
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
        trades.append(ret)

    return trades


def main():
    print("Lade Daten...")
    daily_counts = load_daily_counts()
    prices = load_prices()

    min_date = min(set(daily_counts.keys()) | set(prices.keys()))
    max_date = max(set(daily_counts.keys()) | set(prices.keys()))
    current = datetime.strptime(min_date, "%Y-%m-%d")
    end = datetime.strptime(max_date, "%Y-%m-%d")
    all_dates = []
    while current <= end:
        all_dates.append(current.strftime("%Y-%m-%d"))
        current += timedelta(days=1)

    zscores = compute_zscore_expanding(daily_counts, all_dates)

    # Alle OOS-Trades sammeln
    all_returns = []
    for fold in FOLDS:
        trades = get_oos_trades(zscores, prices, THRESHOLD, fold["oos_start"], fold["oos_end"])
        all_returns.extend(trades)

    returns = np.array(all_returns)
    n_trades = len(returns)

    # Verteilungs-Statistiken
    mu = returns.mean()
    sigma = returns.std()
    skew = stats.skew(returns)
    kurt = stats.kurtosis(returns)  # Excess Kurtosis (normal = 0)
    median = np.median(returns)
    min_ret = returns.min()
    max_ret = returns.max()

    print(f"\n{'='*50}")
    print(f"OOS Trade-Verteilung (n={n_trades})")
    print(f"{'='*50}")
    print(f"  Erwartungswert (mu):    {mu*100:+.4f}%")
    print(f"  Standardabweichung:     {sigma*100:.4f}%")
    print(f"  Median:                 {median*100:+.4f}%")
    print(f"  Skewness:               {skew:+.3f}")
    print(f"  Excess Kurtosis:        {kurt:+.3f}")
    print(f"  Min Return:             {min_ret*100:+.4f}%")
    print(f"  Max Return:             {max_ret*100:+.4f}%")

    if kurt > 0:
        print(f"  → Fat Tails vorhanden (Kurtosis > 0)")
    else:
        print(f"  → Thin Tails (Kurtosis < 0)")

    if abs(skew) > 0.5:
        direction = "rechts" if skew > 0 else "links"
        print(f"  → Deutliche {direction}-Schiefe")

    # Monte Carlo: Resample aus echten Returns (Bootstrap)
    print(f"\nMonte Carlo: {N_SIMULATIONS} Simulationen mit je {n_trades} Trades...")

    np.random.seed(42)
    all_equities = np.ones((N_SIMULATIONS, n_trades + 1))

    for sim in range(N_SIMULATIONS):
        sampled = np.random.choice(returns, size=n_trades, replace=True)
        for t in range(n_trades):
            all_equities[sim, t + 1] = all_equities[sim, t] * (1 + sampled[t])

    final_values = all_equities[:, -1]

    # MC Statistiken
    mc_mean = final_values.mean()
    mc_median = np.median(final_values)
    mc_p5 = np.percentile(final_values, 5)
    mc_p25 = np.percentile(final_values, 25)
    mc_p75 = np.percentile(final_values, 75)
    mc_p95 = np.percentile(final_values, 95)
    prob_profit = (final_values > 1.0).sum() / N_SIMULATIONS * 100
    prob_loss_10 = (final_values < 0.9).sum() / N_SIMULATIONS * 100

    print(f"\n{'='*50}")
    print(f"Monte Carlo Ergebnisse")
    print(f"{'='*50}")
    print(f"  Mean Final Equity:      {mc_mean:.4f} ({(mc_mean-1)*100:+.2f}%)")
    print(f"  Median Final Equity:    {mc_median:.4f} ({(mc_median-1)*100:+.2f}%)")
    print(f"  5th Percentile:         {mc_p5:.4f} ({(mc_p5-1)*100:+.2f}%)")
    print(f"  25th Percentile:        {mc_p25:.4f} ({(mc_p25-1)*100:+.2f}%)")
    print(f"  75th Percentile:        {mc_p75:.4f} ({(mc_p75-1)*100:+.2f}%)")
    print(f"  95th Percentile:        {mc_p95:.4f} ({(mc_p95-1)*100:+.2f}%)")
    print(f"  P(Gewinn):              {prob_profit:.1f}%")
    print(f"  P(Verlust > 10%):       {prob_loss_10:.1f}%")

    # Plot: Alle Equity-Kurven einzeln
    fig, ax = plt.subplots(figsize=(14, 7))

    x = np.arange(n_trades + 1)

    # Farbe nach Endwert: grün = Gewinn, rot = Verlust
    for sim in range(N_SIMULATIONS):
        final = all_equities[sim, -1]
        color = "#2ecc71" if final >= 1.0 else "#e74c3c"
        ax.plot(x, all_equities[sim], color=color, alpha=0.03, linewidth=0.5)

    ax.axhline(y=1.0, color="white", linestyle="--", linewidth=0.8, alpha=0.5)
    ax.set_xlabel("Trade #", fontsize=12)
    ax.set_ylabel("Equity", fontsize=12)
    ax.set_title(f"Monte Carlo — {N_SIMULATIONS} Equity-Kurven, {n_trades} Trades (z > {THRESHOLD})\n"
                 f"P(Gewinn) = {prob_profit:.1f}%  |  mu = {mu*100:+.3f}%  |  Skew = {skew:+.2f}  |  Kurt = {kurt:+.2f}",
                 fontsize=12, fontweight="bold")
    ax.set_facecolor("#1a1a2e")
    fig.patch.set_facecolor("#0d0d1a")
    ax.tick_params(colors="white")
    ax.xaxis.label.set_color("white")
    ax.yaxis.label.set_color("white")
    ax.title.set_color("white")
    for spine in ax.spines.values():
        spine.set_color("white")
    ax.grid(alpha=0.1, color="white")

    plt.tight_layout()
    plt.savefig(os.path.join(OUTPUT_DIR, "monte_carlo.png"), dpi=150, facecolor=fig.get_facecolor())
    plt.close()
    print(f"\n  monte_carlo.png erstellt")

    # Ergebnisse speichern
    mc_results = {
        "n_trades": n_trades,
        "distribution": {
            "mean": round(mu * 100, 4),
            "std": round(sigma * 100, 4),
            "median": round(median * 100, 4),
            "skewness": round(skew, 3),
            "excess_kurtosis": round(kurt, 3),
            "min": round(min_ret * 100, 4),
            "max": round(max_ret * 100, 4),
        },
        "monte_carlo": {
            "simulations": N_SIMULATIONS,
            "mean_final": round(mc_mean, 4),
            "median_final": round(mc_median, 4),
            "p5": round(mc_p5, 4),
            "p25": round(mc_p25, 4),
            "p75": round(mc_p75, 4),
            "p95": round(mc_p95, 4),
            "prob_profit_pct": round(prob_profit, 1),
            "prob_loss_10pct": round(prob_loss_10, 1),
        },
        "trade_returns": [round(r * 100, 4) for r in returns],
    }
    with open(os.path.join(OUTPUT_DIR, "monte_carlo_results.json"), "w") as f:
        json.dump(mc_results, f, indent=2)


if __name__ == "__main__":
    main()
