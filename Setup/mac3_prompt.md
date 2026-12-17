# Arctic Shift Scraper — Mac 3 Auftrag

## Dein Zeitraum: Dezember 2022 bis Dezember 2026

Du bist eine von 3 parallelen Sessions die Reddit-Daten aus dem Arctic Shift Archiv filtern.
Dieser Mac ist für **Dezember 2022 bis Dezember 2026** zuständig (49 Monate).

## Aufteilung gesamt

| Maschine | Zeitraum | Monate | Output-Ordner |
|---|---|---|---|
| Server | 2015-06 bis 2019-04 | 47 | results_server/ |
| Mac 2 | 2019-05 bis 2022-11 | 43 | results_mac2/ |
| **Mac 3 (DU)** | **2022-12 bis 2026-12** | **49** | **results_mac3/** |

## Setup (einmalig)

```bash
# 1. Repo klonen
cd ~/Desktop
git clone https://github.com/youssefforlive/Rami.git
cd Rami

# 2. Dependencies installieren
pip3 install polars requests openpyxl huggingface_hub

# 3. .env Datei erstellen mit HF Token
echo "HF_TOKEN=DEIN_HF_TOKEN_HIER" > .env
# Token bekommst du von Youssef — NICHT ins Repo committen!
```

## Scraper starten

```bash
cd ~/Desktop/Rami
python3 -u Daten/arctic_scraper_v2.py \
    --keywords KeywoardAnalyse/keywords_top30_pro_jahr.xlsx \
    --start 2022-12 \
    --output Daten/results_mac3/ \
    --workers 3
```

## Was passiert
- 55 E-Commerce Keywords werden in Reddit-Posts und Kommentaren gesucht
- Monat für Monat werden Parquet-Dumps von Hugging Face geladen, gefiltert, gelöscht
- Nur Treffer werden gespeichert, Quelldateien sofort gelöscht
- Fortschritt im Terminal sichtbar (Monat X/49, Treffer pro Shard)

## Nach Abschluss: Ergebnisse benennen und pushen

Die Ergebnisse liegen in `Daten/results_mac3/`. Dort sind:
- `submissions/` — Posts mit Keyword-Treffern (Parquet pro Monat)
- `comments/` — Kommentare mit Keyword-Treffern (Parquet pro Monat)
- `stats.json` — Zusammenfassung (Anzahl Treffer, Dauer, Keywords)

**Dateibenennung prüfen** — jede Parquet-Datei heißt `YYYY-MM.parquet` (z.B. `2023-01.parquet`).
Das ist korrekt so, nichts umbenennen.

**Zusammenfassungs-Datei erstellen:**

```bash
cd ~/Desktop/Rami
python3 -c "
import json
from pathlib import Path
stats = json.load(open('Daten/results_mac3/stats.json'))
summary = {
    'maschine': 'Mac 3',
    'zeitraum': '2022-12 bis 2026-12',
    'monate': 49,
    'keywords': stats['keywords_count'],
    'treffer_posts': stats['total_submissions'],
    'treffer_kommentare': stats['total_comments'],
    'dauer_sekunden': stats['duration_seconds'],
    'fertig_am': stats['finished_at'],
    'quelle': 'Arctic Shift (Hugging Face: open-index/arctic)',
    'methode': 'Keyword-Regex auf title+selftext (Posts) und body (Kommentare)'
}
json.dump(summary, open('Daten/results_mac3/zusammenfassung_mac3.json','w'), indent=2, ensure_ascii=False)
print(json.dumps(summary, indent=2, ensure_ascii=False))
"
```

**Committen und pushen:**

```bash
git add Daten/results_mac3/
git commit -m "Mac 3 Ergebnisse: Reddit E-Commerce Keywords 2022-12 bis 2026-12"
git pull
git push
```

## Wichtig
- **Nicht** den Zeitraum ändern — andere Macs bearbeiten die restlichen Monate
- Bei RAM-Problemen: `--workers 2` statt 3
- Dauer: geschätzt 12-24 Stunden (spätere Jahre haben mehr Daten)
- Output-Ordner MUSS `results_mac3` heißen — nicht umbenennen
