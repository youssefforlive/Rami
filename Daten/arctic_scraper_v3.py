#!/usr/bin/env python3
"""
Arctic Shift Reddit Scraper v3 — API-basiert
----------------------------------------------
Statt 1,3 TB Dumps runterzuladen, fragt dieses Script die Arctic Shift API
pro Subreddit ab und filtert lokal nach Keywords. Massiv schneller.

Nutzung:
    python3 arctic_scraper_v3.py --keywords keywords.xlsx --start 2015-06 --output results/
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("ERROR: requests nicht installiert. Bitte: pip install requests")
    sys.exit(1)

try:
    import openpyxl
except ImportError:
    openpyxl = None

# ── Config ──────────────────────────────────────────────────────────────

ARCTIC_API = "https://arctic-shift.photon-reddit.com/api"
REQUEST_DELAY = 1.5  # Sekunden zwischen Requests

# E-Commerce + Vergleichs-Subreddits (aus der Methode-Sheet der xlsx)
SUBREDDITS = [
    # E-Commerce
    "shopify", "ecommerce", "dropship", "dropshipping",
    "Etsy", "EtsySellers", "FulfillmentByAmazon", "AmazonSeller",
    "printondemand",
    # Vergleich/Business
    "Entrepreneur", "smallbusiness", "startups", "sweatystartup",
    "stocks", "investing", "wallstreetbets", "StockMarket", "options",
]

KEEP_FIELDS_POST = [
    "id", "subreddit", "author", "title", "selftext",
    "score", "num_comments", "created_utc", "url", "permalink"
]

KEEP_FIELDS_COMMENT = [
    "id", "subreddit", "author", "body", "score",
    "created_utc", "link_id", "parent_id", "permalink"
]


def load_keywords(path: str) -> list[str]:
    """Keywords aus Excel, CSV oder TXT laden."""
    p = Path(path)
    if p.suffix in (".xlsx", ".xls"):
        if openpyxl is None:
            print("ERROR: openpyxl nicht installiert. Bitte: pip install openpyxl")
            sys.exit(1)
        try:
            wb = openpyxl.load_workbook(p, read_only=True)
            if "Übersicht" in wb.sheetnames:
                ws = wb["Übersicht"]
                rows = list(ws.iter_rows(values_only=True))
                keywords = []
                for r in rows:
                    if r and r[0] and len(r) >= 14 and r[-1] == "behalten":
                        keywords.append(str(r[0]).strip())
                wb.close()
                if keywords:
                    return keywords
            wb.close()
        except Exception:
            pass
        # Fallback
        import polars as pl
        df = pl.read_excel(p)
        keywords = df.get_column(df.columns[0]).drop_nulls().to_list()
        return [str(k).strip() for k in keywords if str(k).strip()]
    elif p.suffix == ".csv":
        return [line.split(",")[0].strip() for line in p.read_text().splitlines()[1:] if line.strip()]
    elif p.suffix == ".txt":
        return [line.strip() for line in p.read_text().splitlines() if line.strip()]
    else:
        print(f"ERROR: Unbekanntes Format: {p.suffix}")
        sys.exit(1)


def build_pattern(keywords: list[str]) -> re.Pattern:
    escaped = [re.escape(k) for k in keywords]
    return re.compile("|".join(escaped), re.IGNORECASE)


def api_search(endpoint: str, params: dict, max_retries: int = 5) -> list[dict]:
    """Einzelner API-Call mit Retry-Logik."""
    url = f"{ARCTIC_API}/{endpoint}"
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, params=params, timeout=30)
            if resp.status_code == 429:
                wait = min(30, 2 ** (attempt + 1))
                print(f"      Rate-limited, warte {wait}s...", flush=True)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            if data.get("error"):
                if "Timeout" in str(data["error"]):
                    wait = min(30, 2 ** (attempt + 1))
                    print(f"      API Timeout, warte {wait}s...", flush=True)
                    time.sleep(wait)
                    continue
                return []
            return data.get("data") or []
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)
            else:
                print(f"      ERROR: {e}", flush=True)
    return []


def fetch_all_posts(subreddit: str, after: str, before: str) -> list[dict]:
    """Holt ALLE Posts eines Subreddits in einem Zeitraum via Pagination."""
    all_posts = []
    params = {
        "subreddit": subreddit,
        "after": after,
        "before": before,
        "limit": 100,
        "sort": "asc",
    }

    while True:
        batch = api_search("posts/search", params)
        if not batch:
            break
        all_posts.extend(batch)
        # Pagination: nächste Seite ab letztem Timestamp
        last_utc = batch[-1].get("created_utc")
        if last_utc:
            params["after"] = str(last_utc)
        if len(batch) < 100:
            break
        time.sleep(REQUEST_DELAY)

    return all_posts


def fetch_all_comments(subreddit: str, after: str, before: str) -> list[dict]:
    """Holt ALLE Kommentare eines Subreddits in einem Zeitraum via Pagination."""
    all_comments = []
    params = {
        "subreddit": subreddit,
        "after": after,
        "before": before,
        "limit": 100,
        "sort": "asc",
    }

    while True:
        batch = api_search("comments/search", params)
        if not batch:
            break
        all_comments.extend(batch)
        last_utc = batch[-1].get("created_utc")
        if last_utc:
            params["after"] = str(last_utc)
        if len(batch) < 100:
            break
        time.sleep(REQUEST_DELAY)

    return all_comments


def filter_posts(posts: list[dict], pattern: re.Pattern) -> list[dict]:
    """Filtert Posts nach Keywords in title + selftext."""
    hits = []
    for p in posts:
        text = f"{p.get('title', '')} {p.get('selftext', '')}"
        if pattern.search(text):
            hits.append({k: p.get(k) for k in KEEP_FIELDS_POST if k in p})
    return hits


def filter_comments(comments: list[dict], pattern: re.Pattern) -> list[dict]:
    """Filtert Kommentare nach Keywords in body."""
    hits = []
    for c in comments:
        body = c.get("body", "")
        if pattern.search(body):
            hits.append({k: c.get(k) for k in KEEP_FIELDS_COMMENT if k in c})
    return hits


def get_months(start: str, end: str | None = None) -> list[tuple[int, int]]:
    start_dt = datetime.strptime(start, "%Y-%m")
    end_dt = datetime.strptime(end, "%Y-%m") if end else datetime.now()
    months = []
    current = start_dt
    while current <= end_dt:
        months.append((current.year, current.month))
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
    return months


def run(keywords_path: str, start: str, end: str | None, output: str):
    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Keywords laden: {keywords_path}", flush=True)
    keywords = load_keywords(keywords_path)
    print(f"  {len(keywords)} Keywords geladen", flush=True)
    pattern = build_pattern(keywords)

    months = get_months(start, end)
    print(f"Zeitraum: {start} bis {end or 'heute'} ({len(months)} Monate)", flush=True)
    print(f"Subreddits: {len(SUBREDDITS)}", flush=True)
    print(f"Output: {output_dir.absolute()}\n", flush=True)

    total_posts = 0
    total_comments = 0
    start_time = time.time()

    for i, (year, month) in enumerate(months, 1):
        month_str = f"{year}-{month:02d}"
        after_date = f"{year}-{month:02d}-01"
        if month < 12:
            before_date = f"{year}-{month+1:02d}-01"
        else:
            before_date = f"{year+1}-01-01"
        print(f"═══ [{i}/{len(months)}] {month_str} ═══", flush=True)

        month_posts = []
        month_comments = []

        for sub in SUBREDDITS:
            # Posts
            posts = fetch_all_posts(sub, after_date, before_date)
            hits_p = filter_posts(posts, pattern) if posts else []

            # Kommentare
            comments = fetch_all_comments(sub, after_date, before_date)
            hits_c = filter_comments(comments, pattern) if comments else []

            if hits_p or hits_c:
                print(f"  r/{sub}: {len(hits_p)} Posts, {len(hits_c)} Kommentare", flush=True)
                month_posts.extend(hits_p)
                month_comments.extend(hits_c)

            time.sleep(REQUEST_DELAY)

        # Monat speichern
        if month_posts:
            out_p = output_dir / "submissions" / f"{month_str}.json"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            with open(out_p, "w") as f:
                json.dump(month_posts, f, ensure_ascii=False)
            total_posts += len(month_posts)
            print(f"  → {len(month_posts)} Posts gespeichert", flush=True)

        if month_comments:
            out_c = output_dir / "comments" / f"{month_str}.json"
            out_c.parent.mkdir(parents=True, exist_ok=True)
            with open(out_c, "w") as f:
                json.dump(month_comments, f, ensure_ascii=False)
            total_comments += len(month_comments)
            print(f"  → {len(month_comments)} Kommentare gespeichert", flush=True)

        if not month_posts and not month_comments:
            print(f"  Keine Treffer", flush=True)

    elapsed = time.time() - start_time
    hours = int(elapsed // 3600)
    mins = int((elapsed % 3600) // 60)

    print(f"\n{'═'*50}", flush=True)
    print(f"FERTIG in {hours}h {mins}m", flush=True)
    print(f"  Posts mit Keywords:      {total_posts}", flush=True)
    print(f"  Kommentare mit Keywords: {total_comments}", flush=True)
    print(f"  Ergebnisse in: {output_dir.absolute()}", flush=True)

    stats = {
        "version": "v3-api",
        "keywords_file": keywords_path,
        "keywords_count": len(keywords),
        "subreddits": SUBREDDITS,
        "start": start,
        "end": end or "today",
        "total_submissions": total_posts,
        "total_comments": total_comments,
        "duration_seconds": int(elapsed),
        "finished_at": datetime.now().isoformat()
    }
    with open(output_dir / "stats.json", "w") as f:
        json.dump(stats, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Arctic Shift Reddit Keyword Scraper v3 (API)")
    parser.add_argument("--keywords", required=True, help="Pfad zur Keywords-Datei (.xlsx, .csv, .txt)")
    parser.add_argument("--start", default="2015-06", help="Startmonat (YYYY-MM)")
    parser.add_argument("--end", default=None, help="Endmonat (YYYY-MM)")
    parser.add_argument("--output", default="results", help="Output-Ordner")
    args = parser.parse_args()

    run(args.keywords, args.start, args.end, args.output)
