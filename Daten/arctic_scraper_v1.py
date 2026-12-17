#!/usr/bin/env python3
"""
Arctic Shift Reddit Archiv Scraper
-----------------------------------
Lädt monatliche Parquet-Dumps von Hugging Face (open-index/arctic),
filtert Posts und Kommentare nach Keywords und speichert nur die Treffer.

Streaming-Ansatz: Ein Monat wird geladen, gefiltert, Treffer gespeichert,
dann wird die Quelldatei gelöscht → braucht nur ~2-3 GB temporär.

Nutzung:
    python3 arctic_scraper.py --keywords keywords.xlsx --start 2015-06 --output results/
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import polars as pl
except ImportError:
    print("ERROR: polars nicht installiert. Bitte: pip install polars")
    sys.exit(1)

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

HF_BASE = "https://huggingface.co/api/datasets/open-index/arctic/tree/main/data"
HF_DOWNLOAD = "https://huggingface.co/datasets/open-index/arctic/resolve/main/data"
CHUNK_TYPES = ["submissions", "comments"]

# Relevante Spalten für Submissions
SUB_COLS = [
    "id", "subreddit", "author", "title", "selftext",
    "score", "num_comments", "created_utc", "url", "permalink"
]

# Relevante Spalten für Comments
COM_COLS = [
    "id", "subreddit", "author", "body", "score",
    "created_utc", "link_id", "parent_id", "permalink"
]


def load_keywords(path: str) -> list[str]:
    """Keywords aus Excel oder CSV laden. Erwartet eine Spalte mit Keywords."""
    p = Path(path)
    if p.suffix in (".xlsx", ".xls"):
        if openpyxl is None:
            print("ERROR: openpyxl nicht installiert. Bitte: pip install openpyxl")
            sys.exit(1)
        df = pl.read_excel(p)
    elif p.suffix == ".csv":
        df = pl.read_csv(p)
    elif p.suffix == ".txt":
        return [line.strip() for line in p.read_text().splitlines() if line.strip()]
    else:
        print(f"ERROR: Unbekanntes Format: {p.suffix} (erwartet: .xlsx, .csv, .txt)")
        sys.exit(1)

    # Erste Spalte als Keywords nehmen
    keywords = df.get_column(df.columns[0]).drop_nulls().to_list()
    return [str(k).strip() for k in keywords if str(k).strip()]


def build_pattern(keywords: list[str]) -> re.Pattern:
    """Kompiliert alle Keywords zu einem einzigen Regex-Pattern (case-insensitive)."""
    escaped = [re.escape(k) for k in keywords]
    pattern = "|".join(escaped)
    return re.compile(pattern, re.IGNORECASE)


def get_months(start: str, end: str | None = None) -> list[tuple[int, int]]:
    """Gibt Liste von (year, month) Tupeln zurück."""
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


def list_parquet_files(data_type: str, year: int, month: int) -> list[str]:
    """Listet alle Parquet-Dateien für einen Monat via HF API."""
    url = f"{HF_BASE}/{data_type}/{year}/{month:02d}"
    try:
        resp = requests.get(url, timeout=30)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        files = resp.json()
        return [f["path"] for f in files if f["path"].endswith(".parquet")]
    except Exception as e:
        print(f"  WARN: Konnte Dateien nicht listen für {data_type}/{year}/{month:02d}: {e}")
        return []


def download_file(remote_path: str, local_path: Path) -> bool:
    """Lädt eine Parquet-Datei von Hugging Face runter."""
    url = f"{HF_DOWNLOAD}/{'/'.join(remote_path.split('/')[1:])}"
    local_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        resp = requests.get(url, stream=True, timeout=300)
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        downloaded = 0

        with open(local_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192 * 16):
                f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded / total * 100
                    print(f"\r    Download: {pct:.1f}% ({downloaded // (1024*1024)} MB)", end="", flush=True)

        print()
        return True
    except Exception as e:
        print(f"\n  ERROR Download: {e}")
        return False


def filter_parquet(file_path: Path, pattern: re.Pattern, data_type: str) -> pl.DataFrame | None:
    """Filtert eine Parquet-Datei nach Keywords."""
    try:
        df = pl.read_parquet(file_path)
    except Exception as e:
        print(f"  ERROR beim Lesen: {e}")
        return None

    if data_type == "submissions":
        # Suche in title + selftext
        search_cols = ["title", "selftext"]
        keep_cols = [c for c in SUB_COLS if c in df.columns]
    else:
        # Suche in body
        search_cols = ["body"]
        keep_cols = [c for c in COM_COLS if c in df.columns]

    # Kombiniere Suchspalten zu einem String
    existing_search = [c for c in search_cols if c in df.columns]
    if not existing_search:
        return None

    combined = df.select(existing_search).fill_null("").select(
        pl.concat_str(existing_search, separator=" ").alias("_search")
    )

    mask = combined.get_column("_search").map_elements(
        lambda x: bool(pattern.search(x)), return_dtype=pl.Boolean
    )

    filtered = df.filter(mask)

    if len(filtered) == 0:
        return None

    available_cols = [c for c in keep_cols if c in filtered.columns]
    return filtered.select(available_cols)


def save_results(df: pl.DataFrame, output_dir: Path, data_type: str, year: int, month: int):
    """Speichert Treffer als Parquet."""
    out_path = output_dir / data_type / f"{year}-{month:02d}.parquet"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out_path)
    print(f"  GESPEICHERT: {len(df)} Treffer → {out_path}")


def run(keywords_path: str, start: str, end: str | None, output: str):
    """Hauptlogik."""
    output_dir = Path(output)
    output_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(output) / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Keywords laden
    print(f"Keywords laden: {keywords_path}")
    keywords = load_keywords(keywords_path)
    print(f"  {len(keywords)} Keywords geladen")
    pattern = build_pattern(keywords)

    # Monate generieren
    months = get_months(start, end)
    print(f"Zeitraum: {start} bis {end or 'heute'} ({len(months)} Monate)")
    print(f"Output: {output_dir.absolute()}\n")

    # Stats
    total_hits_sub = 0
    total_hits_com = 0
    start_time = time.time()

    for i, (year, month) in enumerate(months, 1):
        print(f"═══ [{i}/{len(months)}] {year}-{month:02d} ═══")

        for data_type in CHUNK_TYPES:
            print(f"  {data_type}:")
            files = list_parquet_files(data_type, year, month)

            if not files:
                print(f"    Keine Dateien gefunden")
                continue

            month_hits = None
            print(f"    {len(files)} Dateien gefunden")

            for fi, remote_path in enumerate(files):
                fname = Path(remote_path).name
                local_path = tmp_dir / fname

                print(f"    [{fi+1}/{len(files)}] {fname}")
                if not download_file(remote_path, local_path):
                    continue

                hits = filter_parquet(local_path, pattern, data_type)

                # Tmp-Datei sofort löschen
                local_path.unlink(missing_ok=True)

                if hits is not None:
                    month_hits = pl.concat([month_hits, hits]) if month_hits is not None else hits

            if month_hits is not None and len(month_hits) > 0:
                save_results(month_hits, output_dir, data_type, year, month)
                if data_type == "submissions":
                    total_hits_sub += len(month_hits)
                else:
                    total_hits_com += len(month_hits)
            else:
                print(f"    Keine Treffer")

    # Tmp aufräumen
    shutil.rmtree(tmp_dir, ignore_errors=True)

    elapsed = time.time() - start_time
    hours = int(elapsed // 3600)
    mins = int((elapsed % 3600) // 60)

    print(f"\n{'═'*50}")
    print(f"FERTIG in {hours}h {mins}m")
    print(f"  Posts mit Keywords:      {total_hits_sub}")
    print(f"  Kommentare mit Keywords: {total_hits_com}")
    print(f"  Ergebnisse in: {output_dir.absolute()}")

    # Stats speichern
    stats = {
        "keywords_file": keywords_path,
        "keywords_count": len(keywords),
        "start": start,
        "end": end or "today",
        "total_submissions": total_hits_sub,
        "total_comments": total_hits_com,
        "duration_seconds": int(elapsed),
        "finished_at": datetime.now().isoformat()
    }
    with open(output_dir / "stats.json", "w") as f:
        json.dump(stats, f, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Arctic Shift Reddit Keyword Scraper")
    parser.add_argument("--keywords", required=True, help="Pfad zur Keywords-Datei (.xlsx, .csv, .txt)")
    parser.add_argument("--start", default="2015-06", help="Startmonat (YYYY-MM, default: 2015-06)")
    parser.add_argument("--end", default=None, help="Endmonat (YYYY-MM, default: heute)")
    parser.add_argument("--output", default="results", help="Output-Ordner (default: results/)")
    args = parser.parse_args()

    run(args.keywords, args.start, args.end, args.output)
