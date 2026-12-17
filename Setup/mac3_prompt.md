# Arctic Shift Scraper v3 — Mac 3 Auftrag

## Dein Zeitraum: Dezember 2022 bis Dezember 2026

Du bist eine von 3 parallelen Sessions die Reddit-Daten über die Arctic Shift API filtern.
Dieser Mac ist für **Dezember 2022 bis Dezember 2026** zuständig (49 Monate).

**ACHTUNG:** Die Daten im Arctic Shift Archiv sind für diesen Zeitraum möglicherweise
**lückenhaft** (nicht alle Monate vollständig). Das Script läuft trotzdem durch —
fehlende Daten werden als 0 Treffer geloggt. Am Ende in der stats.json steht
die tatsächliche Anzahl.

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
pip3 install requests openpyxl
```

## Scraper starten

```bash
cd ~/Desktop/Rami
python3 -u Daten/arctic_scraper_v3.py \
    --keywords KeywoardAnalyse/keywords_top30_pro_jahr.xlsx \
    --start 2022-12 \
    --output Daten/results_mac3/
```

## Was passiert
- 55 E-Commerce Keywords werden gesucht
- Pro Monat werden 18 Subreddits über die Arctic Shift API abgefragt
- Posts und Kommentare werden lokal nach Keywords gefiltert
- Treffer werden als JSON pro Monat gespeichert
- Kein großer Download nötig — nur API-Calls (~wenige MB)

## Nach Abschluss: Ergebnisse benennen und pushen

Die Ergebnisse liegen in `Daten/results_mac3/`. Dort sind:
- `submissions/` — Posts mit Keyword-Treffern (JSON pro Monat)
- `comments/` — Kommentare mit Keyword-Treffern (JSON pro Monat)
- `stats.json` — Zusammenfassung

**Zusammenfassungs-Datei erstellen:**

```bash
cd ~/Desktop/Rami
python3 -c "
import json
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
    'quelle': 'Arctic Shift API (arctic-shift.photon-reddit.com)',
    'methode': 'API-Abfrage pro Subreddit + lokale Keyword-Filterung',
    'hinweis': 'Daten ab 2022-12 möglicherweise lückenhaft im Archiv'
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
- **Nicht** den Zeitraum ändern
- Output-Ordner MUSS `results_mac3` heißen
- Dauer: geschätzt 3-5 Stunden
- Bei "Timeout" Meldungen: Script wartet automatisch und versucht erneut
