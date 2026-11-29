# edit-greek-video

Pipeline σε Python + ffmpeg για κάθετα ελληνικά short reels (TikTok / Reels / Shorts):

- απομαγνητοφώνηση με [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- κόψιμο σιωπών / fillers
- ελληνικούς ASS υποτίτλους με highlight ενεργής λέξης
- SFX, zoom, προαιρετικά overlays εικόνων
- καθαρό ήχο (highpass + denoise + loudnorm)

Το αρχικό βίντεο **δεν αλλάζει ποτέ**. Όλα τα παράγωγα πάνε σε `work/` και `output/`.

## Απαιτήσεις

- Windows / macOS / Linux
- Python 3.10+
- ffmpeg με **libass** (για υποτίτλους)

Windows (Winget):

```powershell
winget install --id Gyan.FFmpeg -e
```

macOS: `brew install ffmpeg`  
Ubuntu/Debian: `sudo apt update && sudo apt install -y ffmpeg`

## Setup

```powershell
git clone <repo-url> edit-greek-video
cd edit-greek-video
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # Windows
# source .venv/bin/activate    # macOS/Linux
pip install -r requirements.txt
```

Το πρώτο τρέξιμο κατεβάζει αυτόματα γραμματοσειρά Noto Sans ExtraBold (ελληνικά) και το Haar cascade.

## Γρήγορη χρήση

1. Βάλε το βίντεό σου στο `input/` (π.χ. `input/my_video.MOV`).
2. Στο `config.yaml` βάλε:

```yaml
input: input/my_video.MOV
```

3. Τρέξε το pipeline:

```powershell
.\.venv\Scripts\python.exe scripts\run.py
```

Σταματάει σε checkpoint μετά την απομαγνητοφώνηση. Διόρθωσε το `work/transcript_review.txt` αν χρειάζεται και συνέχισε:

```powershell
.\.venv\Scripts\python.exe scripts\run.py --apply-review --approve-transcript
```

Μετά το πλάνο:

```powershell
.\.venv\Scripts\python.exe scripts\run.py --approve-transcript --approve-plan
```

Ή όλα μαζί (όταν εμπιστεύεσαι το transcript):

```powershell
.\.venv\Scripts\python.exe scripts\run.py --approve-transcript --approve-plan
```

Το τελικό αρχείο: `output/final_reel.mp4` (+ `output/subtitles.srt`).

## Χρήσιμα scripts

| Script | Τι κάνει |
|--------|----------|
| `scripts/run.py` | Ολόκληρο το pipeline με checkpoints |
| `scripts/probe.py` | Πληροφορίες αρχείου |
| `scripts/cleanup.py` | Καθάρισμα ήχου → `work/cut.mp4` |
| `scripts/transcribe.py` | Whisper transcript |
| `scripts/trim.py` | Κοψίματα φράσεων / fillers |
| `scripts/subtitles.py` | ASS + SRT |
| `scripts/plan.py` | Zoom / SFX / overlays |
| `scripts/render.py` | Τελικό render |
| `scripts/setup_assets.py` | Font + cascade + placeholder SFX |

## Ρυθμίσεις (`config.yaml`)

- **Υπότιτλοι:** χρώματα, μέγεθος, θέση (`anchor_y`), λέξεις έμφασης
- **Cuts:** αυτόματο κόψιμο σιωπών
- **Trim:** `remove_phrases`, `remove_ranges` για χειροκίνητα κοψίματα στο `work/cut.mp4`
- **SFX:** `auto: false` + `extra` για ήχους δεμένους σε φράση
- **Overlays:** PNG στο `assets/images/` δεμένα σε φράση
- **Glossary:** `glossary.txt` για σωστή γραφή τεχνικών όρων στο transcript

Παράδειγμα overlay:

```yaml
overlays:
  extra:
    - {phrase: "δες το app", word: "app", asset: assets/images/app.png, size: 720, x: 18, y: 150, duration: 2.0, reason: "Screenshot"}
```

## SFX

Στο `assets/sfx/pixabay/` υπάρχουν δωρεάν ήχοι (Pixabay Content License). Πηγές: `assets/sfx/SOURCES.txt`. Μπορείς να αντικαταστήσεις / προσθέσεις δικά σου αρχεία.

## Σημειώσεις

- Δεν μπαίνει BGM από προεπιλογή (`music.path: null`).
- Μη ανεβάζεις copyrighted audio ή ξένα βίντεο στο repo.
- Τα `work/`, `output/` και τα `.MOV` αγνοούνται από το git.
