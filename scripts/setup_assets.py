"""Download the Greek-capable font, the face cascade, and placeholder sound effects.

Real sound files dropped into assets/sfx are never overwritten. Placeholder
waves are synthesized locally. No copyrighted audio is downloaded.
"""

from __future__ import annotations

import json
import math
import random
import struct
import urllib.request
import wave
from pathlib import Path

from common import ROOT

FONT_URLS = [
    "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSans/NotoSans-ExtraBold.ttf",
    "https://github.com/notofonts/latin-greek-cyrillic/raw/main/fonts/NotoSans/full/ttf/NotoSans-ExtraBold.ttf",
]
HAAR_URL = (
    "https://raw.githubusercontent.com/opencv/opencv/4.x/data/haarcascades/"
    "haarcascade_frontalface_default.xml"
)
REQUIRED_GLYPHS = "ΆΈΉΊΌΎΏάέήίόύώϊϋΐΰςΑαΩωPython"
RATE = 48000
SFX_NAMES = ("whoosh", "pop", "ding", "error", "typing", "riser", "boom", "scratch")


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "edit-greek-video"})
    with urllib.request.urlopen(request, timeout=60) as response:
        destination.write_bytes(response.read())


def _font_report(path: Path) -> tuple[str, list[str]]:
    from fontTools.ttLib import TTFont

    font = TTFont(str(path))
    cmap = font.getBestCmap() or {}
    missing = [char for char in REQUIRED_GLYPHS if ord(char) not in cmap]
    family = "Noto Sans ExtraBold"
    for record in font["name"].names:
        if record.nameID == 1:
            family = record.toUnicode()
            break
    return family, missing


def ensure_font(cfg: dict) -> str:
    relative = cfg.get("subtitles", {}).get("font_file", "assets/fonts/NotoSans-ExtraBold.ttf")
    path = ROOT / relative
    if not path.is_file() or path.stat().st_size < 100_000:
        last_error = "άγνωστο σφάλμα"
        for url in FONT_URLS:
            try:
                print(f"Κατεβάζω γραμματοσειρά από {url}")
                _download(url, path)
                if path.stat().st_size > 100_000:
                    break
            except Exception as exc:
                last_error = str(exc)
        if not path.is_file() or path.stat().st_size < 100_000:
            raise SystemExit(f"Δεν κατέβηκε η γραμματοσειρά με ελληνικά. {last_error}")
    family, missing = _font_report(path)
    if missing:
        raise SystemExit(
            f"Η γραμματοσειρά {path.name} δεν έχει τα ελληνικά γράμματα: {''.join(missing)}. "
            "Δεν τη χρησιμοποιώ, γιατί θα βγουν κενά κουτιά."
        )
    print(f"Γραμματοσειρά: {family} ({path.name}), ελληνικά glyphs εντάξει.")
    return family


def ensure_haar() -> None:
    path = ROOT / "assets" / "haarcascade_frontalface_default.xml"
    if path.is_file() and path.stat().st_size > 100_000:
        return
    print("Κατεβάζω το μοντέλο ανίχνευσης προσώπου (OpenCV Haar, άδεια Apache).")
    _download(HAAR_URL, path)


def _save_wav(path: Path, samples: list[float]) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        frames = bytearray()
        for sample in samples:
            clipped = max(-1.0, min(1.0, sample))
            frames += struct.pack("<h", int(clipped * 32767))
        handle.writeframes(frames)


def _fade(samples: list[float], edge: int = 240) -> list[float]:
    count = len(samples)
    out = []
    for index, sample in enumerate(samples):
        gain = 1.0
        if index < edge:
            gain = index / edge
        if index > count - edge:
            gain = min(gain, (count - index) / edge)
        out.append(sample * gain)
    return out


def _synth(name: str) -> list[float]:
    random.seed(name)
    if name == "whoosh":
        count = int(0.36 * RATE)
        previous = 0.0
        samples = []
        for index in range(count):
            position = index / count
            noise = random.uniform(-1, 1)
            cutoff = 0.04 + 0.45 * position
            previous += cutoff * (noise - previous)
            samples.append(previous * math.sin(math.pi * position) * 0.85)
        return _fade(samples)
    if name == "pop":
        count = int(0.16 * RATE)
        return _fade([0.8 * math.exp(-12 * i / RATE) * math.sin(2 * math.pi * 220 * i / RATE) for i in range(count)])
    if name == "ding":
        count = int(0.42 * RATE)
        samples = []
        for index in range(count):
            t = index / RATE
            env = math.exp(-3.2 * t)
            samples.append(env * (0.45 * math.sin(2 * math.pi * 880 * t) + 0.22 * math.sin(2 * math.pi * 1320 * t)))
        return _fade(samples)
    if name == "error":
        count = int(0.28 * RATE)
        samples = []
        for index in range(count):
            t = index / RATE
            tremolo = 0.55 + 0.45 * math.sin(2 * math.pi * 28 * t)
            samples.append(0.45 * tremolo * math.sin(2 * math.pi * 95 * t))
        return _fade(samples)
    if name == "typing":
        count = int(0.62 * RATE)
        samples = [0.0] * count
        for hit in range(7):
            start = int((0.02 + hit * 0.08) * RATE)
            for index in range(int(0.02 * RATE)):
                if start + index >= count:
                    break
                env = math.exp(-90 * index / RATE)
                noise = random.uniform(-1, 1)
                samples[start + index] += noise * env * 0.55
        return _fade(samples, edge=80)
    if name == "riser":
        count = int(0.8 * RATE)
        samples = []
        for index in range(count):
            t = index / RATE
            freq = 240 + 900 * (t / 0.8)
            phase = 2 * math.pi * (240 * t + 900 * t * t / (2 * 0.8))
            samples.append(0.35 * (t / 0.8) * math.sin(phase) + 0.0 * freq)
        return _fade(samples)
    if name == "boom":
        count = int(0.45 * RATE)
        return _fade([0.7 * math.exp(-6 * i / RATE) * math.sin(2 * math.pi * 55 * i / RATE) for i in range(count)])
    count = int(0.32 * RATE)
    samples = []
    previous = 0.0
    for index in range(count):
        position = index / count
        noise = random.uniform(-1, 1)
        previous += (0.6 - 0.5 * position) * (noise - previous)
        samples.append(previous * (1 - position) * 0.7)
    return _fade(samples)


def ensure_sfx() -> list[str]:
    folder = ROOT / "assets" / "sfx"
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "placeholders.json"
    manifest = {}
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    created: list[str] = []
    for name in SFX_NAMES:
        path = folder / f"{name}.wav"
        if path.is_file() and name not in manifest:
            continue
        if path.is_file() and manifest.get(name) == "placeholder":
            continue
        if not path.is_file():
            _save_wav(path, _synth(name))
            manifest[name] = "placeholder"
            created.append(name)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    note = folder / "SOURCES.txt"
    if not note.is_file():
        note.write_text(
            "Τα wav με σήμανση placeholder στο placeholders.json είναι συνθετικοί ήχοι, όχι έτοιμα SFX.\n"
            "Αντικατάστησέ τα με δωρεάν αρχεία (κράτα το ίδιο όνομα αρχείου):\n"
            "- https://pixabay.com/sound-effects/\n"
            "- https://mixkit.co/free-sound-effects/\n"
            "- https://freesound.org/ (φίλτρο CC0)\n"
            "- YouTube Audio Library\n"
            "Μην βάλεις μουσική με copyright. Ονόματα: whoosh, pop, ding, error, typing, riser, boom, scratch.\n",
            encoding="utf-8",
        )
    return created


def main() -> None:
    from common import load_config

    ensure_font(load_config())
    ensure_haar()
    created = ensure_sfx()
    if created:
        print(
            "Έφτιαξα πρόχειρα sound effects (placeholders): "
            + ", ".join(created)
            + ". Καλύτερα δωρεάν αρχεία: Pixabay, Mixkit, Freesound CC0, YouTube Audio Library. "
            "Οδηγίες στο assets/sfx/SOURCES.txt."
        )
    else:
        print("Τα sound effects στο assets/sfx έμειναν ως έχουν.")


if __name__ == "__main__":
    main()
