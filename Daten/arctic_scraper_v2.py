#!/usr/bin/env python3
"""
Arctic Shift Reddit Archiv Scraper v2
--------------------------------------
Parallelisierte Version: Mehrere Parquet-Shards werden gleichzeitig
heruntergeladen und gefiltert. Default: 5 Workers.

Streaming-Ansatz: Dateien werden nach dem Filtern sofort gelöscht.

Nutzung:
    python3 arctic_scraper_v2.py --keywords keywords.xlsx --start 2015-06 --output results/
    python3 arctic_scraper_v2.py --keywords keywords.xlsx --start 2015-06 --output results/ --workers 4
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

# Schnellere Downloads via Xet
os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"

# Token aus .env laden falls vorhanden
_env_path = Path(__file__).parent.parent / ".env"
if _env_path.exists():
    for line in _env_path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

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
DEFAULT_WORKERS = 5

SUB_COLS = [
    "id", "subreddit", "author", "title", "selftext",
    "score", "num_comments", "created_utc", "url", "permalink"
]

COM_COLS = [
    "id", "subreddit", "author", "body", "score",
    "created_utc", "link_id", "parent_id", "permalink"
]

# Thread-safe print
_print_lock = threading.Lock()


def safe_print(msg: str):
    with _print_lock:
        print(msg, flush=True)


def load_keywords(path: str) -> list[str]:
    """Keywords aus Excel, CSV oder TXT laden.
    Für die Rami-xlsx: liest Sheet 'Übersicht', nimmt Keywords mit Urteil 'behalten'.
    """
    p = Path(path)
    if p.suffix in (".xlsx", ".xls"):
        if openpyxl is None:
            print("ERROR: openpyxl nicht installiert. Bitte: pip install openpyxl")
            sys.exit(1)
        # Versuche Rami-Format: Sheet "Übersicht" mit Keyword + Urteil
        try:
            import openpyxl as oxl
            wb = oxl.load_workbook(p, read_only=True)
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
        # Fallback: erste Spalte
        df = pl.read_excel(p)
    elif p.suffix == ".csv":
        df = pl.read_csv(p)
    elif p.suffix == ".txt":
        return [line.strip() for line in p.read_text().splitlines() if line.strip()]
    else:
        print(f"ERROR: Unbekanntes Format: {p.suffix} (erwartet: .xlsx, .csv, .txt)")
        sys.exit(1)

    keywords = df.get_column(df.columns[0]).drop_nulls().to_list()
    return [str(k).strip() for k in keywords if str(k).strip()]


def build_pattern(keywords: list[str]) -> re.Pattern:
    """Kompiliert alle Keywords zu einem Regex-Pattern."""
    escaped = [re.escape(k) for k in keywords]
    return re.compile("|".join(escaped), re.IGNORECASE)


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
    """Listet alle Parquet-Shards für einen Monat via HF API."""
    url = f"{HF_BASE}/{data_type}/{year}/{month:02d}"
    try:
        resp = requests.get(url, timeout=30)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        files = resp.json()
        return sorted([f["path"] for f in files if f["path"].endswith(".parquet")])
    except Exception as e:
        safe_print(f"  WARN: Dateien listen fehlgeschlagen {data_type}/{year}/{month:02d}: {e}")
        return []


def download_file(remote_path: str, local_path: Path) -> bool:
    """Lädt eine Parquet-Datei von Hugging Face via huggingface_hub + hf_transfer."""
    local_path.parent.mkdir(parents=True, exist_ok=True)
    token = os.environ.get("HF_TOKEN")

    for attempt in range(3):
        try:
            from huggingface_hub import hf_hub_download
            downloaded = hf_hub_download(
                repo_id="open-index/arctic",
                filename=remote_path,
                repo_type="dataset",
                local_dir=str(local_path.parent),
                token=token,
            )
            # hf_hub_download speichert mit Originalstruktur, verschieben
            dl_path = Path(downloaded)
            if dl_path != local_path:
                shutil.move(str(dl_path), str(local_path))
            return True
        except Exception as e:
            if attempt < 2:
                safe_print(f"    Retry {attempt+1}: {e}")
                time.sleep(2 ** attempt)
            else:
                safe_print(f"    ERROR Download nach 3 Versuchen: {e}")
                return False
    return False


def process_shard(remote_path: str, tmp_dir: Path, pattern: re.Pattern,
                  data_type: str, shard_name: str) -> pl.DataFrame | None:
    """Download + Filter einer einzelnen Shard-Datei. Thread-safe."""
    local_path = tmp_dir / f"{threading.current_thread().name}_{shard_name}"

    try:
        # Download
        if not download_file(remote_path, local_path):
            return None

        # Parquet lesen
        try:
            df = pl.read_parquet(local_path)
        except Exception as e:
            safe_print(f"    ERROR Parquet lesen {shard_name}: {e}")
            return None
        finally:
            # Quelldatei SOFORT löschen
            local_path.unlink(missing_ok=True)

        # Filtern
        if data_type == "submissions":
            search_cols = ["title", "selftext"]
            keep_cols = [c for c in SUB_COLS if c in df.columns]
        else:
            search_cols = ["body"]
            keep_cols = [c for c in COM_COLS if c in df.columns]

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
        result = filtered.select(available_cols)
        safe_print(f"    {shard_name}: {len(result)} Treffer")
        return result

    except Exception as e:
        safe_print(f"    ERROR {shard_name}: {e}")
        local_path.unlink(missing_ok=True)
        return None


def save_results(df: pl.DataFrame, output_dir: Path, data_type: str, year: int, month: int):
    """Speichert Treffer als Parquet."""
    out_path = output_dir / data_type / f"{year}-{month:02d}.parquet"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out_path)
    safe_print(f"  GESPEICHERT: {len(df)} Treffer → {out_path}")


def get_ram_usage_mb() -> float:
    """Aktuellen RAM-Verbrauch des Prozesses in MB."""
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux: KB → MB
    except Exception:
        return 0


def run(keywords_path: str, start: str, end: str | None, output: str, workers: int):
    """Hauptlogik mit parallelen Downloads."""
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
    print(f"Workers: {workers}")
    print(f"Output: {output_dir.absolute()}\n")

    # Stats
    total_hits_sub = 0
    total_hits_com = 0
    start_time = time.time()

    for i, (year, month) in enumerate(months, 1):
        print(f"═══ [{i}/{len(months)}] {year}-{month:02d} ═══")

        for data_type in CHUNK_TYPES:
            files = list_parquet_files(data_type, year, month)

            if not files:
                print(f"  {data_type}: keine Dateien")
                continue

            print(f"  {data_type}: {len(files)} Shards, {workers} parallel")
            month_results = []

            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {}
                for remote_path in files:
                    shard_name = Path(remote_path).name
                    future = executor.submit(
                        process_shard, remote_path, tmp_dir, pattern,
                        data_type, shard_name
                    )
                    futures[future] = shard_name

                for future in as_completed(futures):
                    shard_name = futures[future]
                    try:
                        result = future.result()
                        if result is not None:
                            month_results.append(result)
                    except Exception as e:
                        safe_print(f"    ERROR {shard_name}: {e}")

            if month_results:
                combined = pl.concat(month_results)
                save_results(combined, output_dir, data_type, year, month)
                if data_type == "submissions":
                    total_hits_sub += len(combined)
                else:
                    total_hits_com += len(combined)
            else:
                print(f"  {data_type}: keine Treffer")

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

    stats = {
        "version": "v2",
        "workers": workers,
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
    parser = argparse.ArgumentParser(description="Arctic Shift Reddit Keyword Scraper v2 (parallel)")
    parser.add_argument("--keywords", required=True, help="Pfad zur Keywords-Datei (.xlsx, .csv, .txt)")
    parser.add_argument("--start", default="2015-06", help="Startmonat (YYYY-MM, default: 2015-06)")
    parser.add_argument("--end", default=None, help="Endmonat (YYYY-MM, default: heute)")
    parser.add_argument("--output", default="results", help="Output-Ordner (default: results/)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help=f"Parallele Downloads (default: {DEFAULT_WORKERS})")
    args = parser.parse_args()

    run(args.keywords, args.start, args.end, args.output, args.workers)
