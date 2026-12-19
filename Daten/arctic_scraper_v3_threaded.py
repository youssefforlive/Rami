#!/usr/bin/env python3
"""
Arctic Shift Reddit Scraper v3 — Threaded Edition
---------------------------------------------------
ThreadPoolExecutor statt multiprocessing für I/O-bound API-Calls.
Jeder Thread bearbeitet einen Monat: alle Posts/Comments laden, lokal filtern.
Überspringt bereits fertige Monate.
"""

import argparse
import json
import os
import re
import sys
import time
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from threading import Lock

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
REQUEST_DELAY = 1.5

SUBREDDITS = [
    "shopify", "ecommerce", "dropship", "dropshipping",
    "Etsy", "EtsySellers", "FulfillmentByAmazon", "AmazonSeller",
    "printondemand",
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

print_lock = Lock()
stats_lock = Lock()
global_stats = {"posts": 0, "comments": 0, "done": 0, "errors": 0}


def log(msg):
    with print_lock:
        print(msg, flush=True)


def load_keywords(path: str) -> list[str]:
    p = Path(path)
    if p.suffix in (".xlsx", ".xls"):
        if openpyxl is None:
            print("ERROR: openpyxl nicht installiert.")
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
        import polars as pl
        df = pl.read_excel(p)
        keywords = df.get_column(df.columns[0]).drop_nulls().to_list()
        return [str(k).strip() for k in keywords if str(k).strip()]
    elif p.suffix == ".csv":
        return [line.split(",")[0].strip() for line in p.read_text().splitlines()[1:] if line.strip()]
    elif p.suffix == ".txt":
        return [line.strip() for line in p.read_text().splitlines() if line.strip()]
    else:
        sys.exit(1)


def build_pattern(keywords: list[str]) -> re.Pattern:
    escaped = [re.escape(k) for k in keywords]
    return re.compile("|".join(escaped), re.IGNORECASE)


def api_search(endpoint: str, params: dict, max_retries: int = 8) -> list[dict]:
    url = f"{ARCTIC_API}/{endpoint}"
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, params=params, timeout=60)
            if resp.status_code in (429, 422, 500, 502, 503):
                wait = min(60, 2 ** (attempt + 1))
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            if data.get("error"):
                err = str(data["error"])
                if "Timeout" in err or "Too many" in err:
                    wait = min(60, 2 ** (attempt + 1))
                    time.sleep(wait)
                    continue
                return []
            return data.get("data") or []
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)
            else:
                log(f"      API ERROR: {e}")
                with stats_lock:
                    global_stats["errors"] += 1
    return []


def fetch_all_posts(subreddit: str, after: str, before: str) -> list[dict]:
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
        last_utc = batch[-1].get("created_utc")
        if last_utc:
            params["after"] = datetime.utcfromtimestamp(int(last_utc)).strftime("%Y-%m-%dT%H:%M:%S")
        if len(batch) < 100:
            break
        time.sleep(REQUEST_DELAY)
    return all_posts


def fetch_all_comments(subreddit: str, after: str, before: str) -> list[dict]:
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
            params["after"] = datetime.utcfromtimestamp(int(last_utc)).strftime("%Y-%m-%dT%H:%M:%S")
        if len(batch) < 100:
            break
        time.sleep(REQUEST_DELAY)
    return all_comments


def filter_posts(posts, pattern):
    hits = []
    for p in posts:
        text = f"{p.get('title', '')} {p.get('selftext', '')}"
        if pattern.search(text):
            hits.append({k: p.get(k) for k in KEEP_FIELDS_POST if k in p})
    return hits


def filter_comments(comments, pattern):
    hits = []
    for c in comments:
        if pattern.search(c.get("body", "")):
            hits.append({k: c.get(k) for k in KEEP_FIELDS_COMMENT if k in c})
    return hits


def process_month(year, month, pattern, output_dir, month_idx, total_months):
    month_str = f"{year}-{month:02d}"

    # Skip fertige
    marker = Path(output_dir) / ".done" / f"{month_str}.done"
    if marker.exists():
        log(f"  {month_str} — überspringe (fertig)")
        with stats_lock:
            global_stats["done"] += 1
        return

    after_date = f"{year}-{month:02d}-01"
    if month < 12:
        before_date = f"{year}-{month+1:02d}-01"
    else:
        before_date = f"{year+1}-01-01"

    log(f"═══ [{month_idx}/{total_months}] {month_str} starte... ═══")

    month_posts = []
    month_comments = []

    for sub in SUBREDDITS:
        posts = fetch_all_posts(sub, after_date, before_date)
        hits_p = filter_posts(posts, pattern) if posts else []

        comments = fetch_all_comments(sub, after_date, before_date)
        hits_c = filter_comments(comments, pattern) if comments else []

        if hits_p or hits_c:
            log(f"    {month_str} r/{sub}: {len(hits_p)} Posts, {len(hits_c)} Kommentare")
            month_posts.extend(hits_p)
            month_comments.extend(hits_c)

        time.sleep(REQUEST_DELAY)

    # Speichern
    out_dir = Path(output_dir)
    sub_file = out_dir / "submissions" / f"{month_str}.json"
    com_file = out_dir / "comments" / f"{month_str}.json"
    sub_file.parent.mkdir(parents=True, exist_ok=True)
    com_file.parent.mkdir(parents=True, exist_ok=True)

    with open(sub_file, "w") as f:
        json.dump(month_posts, f, ensure_ascii=False)
    with open(com_file, "w") as f:
        json.dump(month_comments, f, ensure_ascii=False)

    # Done-Marker
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()

    with stats_lock:
        global_stats["posts"] += len(month_posts)
        global_stats["comments"] += len(month_comments)
        global_stats["done"] += 1

    log(f"  ✓ {month_str} fertig: {len(month_posts)} Posts, {len(month_comments)} Kommentare  [{global_stats['done']}/{total_months}]")


def get_months(start, end=None):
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


def run(keywords_path, start, end, output, num_workers):
    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)

    log(f"Keywords laden: {keywords_path}")
    keywords = load_keywords(keywords_path)
    log(f"  {len(keywords)} Keywords geladen")
    pattern = build_pattern(keywords)

    months = get_months(start, end)
    log(f"Zeitraum: {start} bis {end or 'heute'} ({len(months)} Monate)")
    log(f"Subreddits: {len(SUBREDDITS)}")
    log(f"Worker (Threads): {num_workers}")
    log(f"Output: {output_dir.absolute()}\n")

    start_time = time.time()

    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futures = {}
        for idx, (year, month) in enumerate(months, 1):
            f = executor.submit(process_month, year, month, pattern, str(output_dir), idx, len(months))
            futures[f] = (year, month)

        for f in as_completed(futures):
            try:
                f.result()
            except Exception as e:
                log(f"  THREAD ERROR bei {futures[f]}: {e}")

    elapsed = time.time() - start_time
    hours = int(elapsed // 3600)
    mins = int((elapsed % 3600) // 60)

    log(f"\n{'═'*50}")
    log(f"FERTIG in {hours}h {mins}m")
    log(f"  Posts mit Keywords:      {global_stats['posts']}")
    log(f"  Kommentare mit Keywords: {global_stats['comments']}")
    log(f"  Errors:                  {global_stats['errors']}")
    log(f"  Ergebnisse in: {output_dir.absolute()}")

    stats = {
        "version": "v3-threaded",
        "keywords_file": keywords_path,
        "keywords_count": len(keywords),
        "subreddits": SUBREDDITS,
        "workers": num_workers,
        "start": start,
        "end": end or "today",
        "total_submissions": global_stats["posts"],
        "total_comments": global_stats["comments"],
        "errors": global_stats["errors"],
        "duration_seconds": int(elapsed),
        "finished_at": datetime.now().isoformat()
    }
    with open(output_dir / "stats.json", "w") as f:
        json.dump(stats, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--keywords", required=True)
    parser.add_argument("--start", default="2015-06")
    parser.add_argument("--end", default=None)
    parser.add_argument("--output", default="results")
    parser.add_argument("--workers", type=int, default=9)
    args = parser.parse_args()

    run(args.keywords, args.start, args.end, args.output, args.workers)
