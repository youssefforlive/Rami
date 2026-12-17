# Arctic Shift Scraper — Server (Hetzner)

## Zeitraum: Juni 2015 bis April 2019

Läuft bereits auf dem Server (89.167.47.30).
47 Monate, 3 Workers, Monitor sendet Updates via Telegram (Claudia).

## Aufteilung gesamt

| Maschine | Zeitraum | Monate | Output-Ordner |
|---|---|---|---|
| **Server (DU)** | **2015-06 bis 2019-04** | **47** | **results_server/** |
| Mac 2 | 2019-05 bis 2022-11 | 43 | results_mac2/ |
| Mac 3 | 2022-12 bis 2026-12 | 49 | results_mac3/ |

## Status prüfen

```bash
ssh server "tail -20 /root/rami/Daten/scraper.log"
ssh server "free -h"
```

## Nach Abschluss: Ergebnisse benennen und ins Repo

```bash
# Ergebnisse vom Server holen
scp -r server:/root/rami/Daten/results/ ~/Desktop/Rami/Daten/results_server/

# Zusammenfassung erstellen
cd ~/Desktop/Rami
python3 -c "
import json
stats = json.load(open('Daten/results_server/stats.json'))
summary = {
    'maschine': 'Server (Hetzner)',
    'zeitraum': '2015-06 bis 2019-04',
    'monate': 47,
    'keywords': stats['keywords_count'],
    'treffer_posts': stats['total_submissions'],
    'treffer_kommentare': stats['total_comments'],
    'dauer_sekunden': stats['duration_seconds'],
    'fertig_am': stats['finished_at'],
    'quelle': 'Arctic Shift (Hugging Face: open-index/arctic)',
    'methode': 'Keyword-Regex auf title+selftext (Posts) und body (Kommentare)'
}
json.dump(summary, open('Daten/results_server/zusammenfassung_server.json','w'), indent=2, ensure_ascii=False)
print(json.dumps(summary, indent=2, ensure_ascii=False))
"

# Committen und pushen
git add Daten/results_server/
git commit -m "Server Ergebnisse: Reddit E-Commerce Keywords 2015-06 bis 2019-04"
git pull
git push
```

## Wenn alle 3 fertig sind: Zusammenführen

Wenn alle 3 Ergebnis-Ordner im Repo sind (`results_server/`, `results_mac2/`, `results_mac3/`),
die Daten zu einer Gesamtdatei zusammenführen:

```bash
cd ~/Desktop/Rami
python3 -c "
import polars as pl, json
from pathlib import Path

alle_posts = []
alle_kommentare = []

for ordner in ['results_server', 'results_mac2', 'results_mac3']:
    p = Path(f'Daten/{ordner}')
    for f in sorted((p / 'submissions').glob('*.parquet')):
        alle_posts.append(pl.read_parquet(f))
    for f in sorted((p / 'comments').glob('*.parquet')):
        alle_kommentare.append(pl.read_parquet(f))

posts = pl.concat(alle_posts).sort('created_utc')
kommentare = pl.concat(alle_kommentare).sort('created_utc')

out = Path('Daten/final')
out.mkdir(exist_ok=True)
posts.write_parquet(out / 'alle_posts_2015-2026.parquet')
kommentare.write_parquet(out / 'alle_kommentare_2015-2026.parquet')
posts.write_csv(out / 'alle_posts_2015-2026.csv')
kommentare.write_csv(out / 'alle_kommentare_2015-2026.csv')

print(f'Posts: {len(posts)}')
print(f'Kommentare: {len(kommentare)}')
print(f'Zeitraum: {posts[\"created_utc\"].min()} bis {posts[\"created_utc\"].max()}')
print(f'Gespeichert in Daten/final/')
"
```

Das erstellt:
- `Daten/final/alle_posts_2015-2026.parquet` — alle gefilterten Posts
- `Daten/final/alle_kommentare_2015-2026.parquet` — alle gefilterten Kommentare
- Zusätzlich als CSV für einfachen Zugriff
