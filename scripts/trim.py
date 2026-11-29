"""Content trims after transcription: remove chosen phrases and filler sounds (εεε, εμ).

Reads work/cut.mp4 + work/transcript.json (never changed here) and writes
work/edit.mp4 + work/transcript_edit.json. Subtitles, plan and render use those.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from common import ROOT, load_config, load_json, require_ok, run_cmd, save_json, tool_exe
from greektext import normalize_match

_FILLER_PROMPT = "Εεε, λοιπόν... εμ, δηλαδή, εεε, ξέρεις, μμμ, εε, αα."
_FILLER_RE = re.compile(r"^(ε+|ε+μ+|μ+|α+|ε+ε+|ehm*|uh+|um+)$")


def _plain(token: str) -> str:
    text = unicodedata.normalize("NFD", token.lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^\w]", "", text)


def detect_fillers(cut: Path, force: bool = False) -> list[dict]:
    """Second whisper pass prompted with fillers, so it writes them down with timings."""
    cache = ROOT / "work" / "fillers.json"
    stat = cut.stat()
    signature = {"source_mtime": stat.st_mtime, "source_size": stat.st_size}
    if cache.is_file() and not force:
        payload = load_json(cache)
        if isinstance(payload, dict) and all(payload.get(k) == v for k, v in signature.items()):
            return payload["fillers"]

    from transcribe import _choose_model
    import av

    if not getattr(av.open, "_edit_greek_wrapped", False):
        _av_open = av.open

        def _open_compat(*args, **kwargs):
            kwargs.pop("metadata_errors", None)
            return _av_open(*args, **kwargs)

        _open_compat._edit_greek_wrapped = True
        av.open = _open_compat
    from faster_whisper import WhisperModel

    cfg = load_config()
    model_name, device, compute = _choose_model(cfg)
    print("Ψάχνω «εεε» / «εμ» με δεύτερο πέρασμα του μοντέλου...")
    model = WhisperModel(
        model_name, device=device, compute_type=compute, download_root=str(ROOT / "work" / "models")
    )
    segments, _info = model.transcribe(
        str(cut),
        language="el",
        word_timestamps=True,
        vad_filter=False,
        condition_on_previous_text=False,
        initial_prompt=_FILLER_PROMPT,
        beam_size=5,
        temperature=0.0,
    )
    words, fillers = [], []
    for segment in segments:
        for word in segment.words or []:
            token = (word.word or "").strip()
            if not token:
                continue
            item = {"word": token, "start": round(float(word.start), 3), "end": round(float(word.end), 3)}
            words.append(item)
            if _FILLER_RE.match(_plain(token)):
                fillers.append(item)
                print(f"  εεε στο {item['start']:.2f}-{item['end']:.2f}: {token}")
    save_json(cache, {**signature, "fillers": fillers, "words": words})
    return fillers


def _phrase_ranges(words: list[dict], phrases: list[str]) -> list[tuple[float, float, str]]:
    keys = [normalize_match(w["word"]) for w in words]
    ranges = []
    for phrase in phrases:
        target = [normalize_match(t) for t in phrase.split() if normalize_match(t)]
        if not target:
            continue
        found = False
        for i in range(len(keys) - len(target) + 1):
            if keys[i:i + len(target)] == target:
                last = i + len(target) - 1
                start = float(words[i]["start"])
                nxt = float(words[last + 1]["start"]) if last + 1 < len(words) else float(words[last]["end"])
                end = max(float(words[last]["end"]), nxt - 0.04)
                ranges.append((start, end, f"φράση «{phrase}»"))
                found = True
                break
        if not found:
            print(f"Δεν βρήκα τη φράση «{phrase}» στο κείμενο. Την αγνοώ.")
    return ranges


def _filler_ranges(fillers: list[dict], words: list[dict], pad: float) -> list[tuple[float, float, str]]:
    """Cut a filler only where it does not eat into a real word (keeps 'ε' inside speech safe)."""
    ranges = []
    for filler in fillers:
        start, end = float(filler["start"]) - pad, float(filler["end"]) + pad
        for word in words:
            ws, we = float(word["start"]), float(word["end"])
            # Real word clearly inside the filler span: whisper was wrong, skip this one.
            if ws >= start and we <= end and we - ws > 0.12 and len(_plain(word["word"])) > 2:
                break
        else:
            # Trim against neighbours so a word's core is never cut.
            for word in words:
                ws, we = float(word["start"]), float(word["end"])
                core_s, core_e = ws + 0.05, we - 0.05
                if core_e <= core_s:
                    continue
                if core_s < start < core_e:
                    start = core_e
                if core_s < end < core_e:
                    end = core_s
            if end - start >= 0.15:
                ranges.append((start, end, f"filler «{filler['word']}»"))
    return ranges


def _merge(ranges: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    merged: list[tuple[float, float, str]] = []
    for start, end, why in sorted(ranges):
        if merged and start <= merged[-1][1] + 0.05:
            s, e, w = merged[-1]
            merged[-1] = (s, max(e, end), w + " + " + why)
        else:
            merged.append((start, end, why))
    return merged


def _remap(t: float, removed: list[tuple[float, float, str]]) -> float:
    shift = 0.0
    for start, end, _why in removed:
        if t >= end:
            shift += end - start
        elif t > start:
            return start - shift
    return t - shift


def build(force_fillers: bool = False) -> dict:
    cfg = load_config().get("trim", {}) or {}
    cut = ROOT / "work" / "cut.mp4"
    payload = load_json(ROOT / "work" / "transcript.json")
    words = payload["words"]
    from probe import probe_file

    duration = float(probe_file(cut)["duration"])

    ranges = _phrase_ranges(words, list(cfg.get("remove_phrases") or []))
    for item in cfg.get("remove_ranges") or []:
        ranges.append((float(item[0]), float(item[1]), str(item[2]) if len(item) > 2 else "χειροκίνητο κόψιμο"))
    if cfg.get("remove_fillers", True):
        ranges += _filler_ranges(detect_fillers(cut, force_fillers), words, float(cfg.get("filler_pad", 0.03)))
    removed = [(max(0.0, s), min(duration, e), w) for s, e, w in _merge(ranges) if e - s > 0.05]

    kept_words = []
    for word in words:
        ws, we = float(word["start"]), float(word["end"])
        mid = (ws + we) / 2
        if any(s <= mid <= e for s, e, _ in removed):
            continue
        new = dict(word)
        new["start"] = round(_remap(ws, removed), 3)
        new["end"] = round(max(new["start"] + 0.05, _remap(we, removed)), 3)
        kept_words.append(new)

    if kept_words and removed and removed[0][0] <= 0.05:
        first = kept_words[0]["word"]
        kept_words[0]["word"] = first[:1].upper() + first[1:]

    keeps, cursor = [], 0.0
    for start, end, _why in removed:
        if start > cursor:
            keeps.append((cursor, start))
        cursor = end
    if cursor < duration:
        keeps.append((cursor, duration))

    destination = ROOT / "work" / "edit.mp4"
    expr = "+".join(f"between(t\\,{a:.3f}\\,{b:.3f})" for a, b in keeps)
    graph = (
        f"[0:v]select='{expr}',setpts=N/FRAME_RATE/TB[v];"
        f"[0:a]aselect='{expr}',asetpts=N/SR/TB[a]"
    )
    graph_file = ROOT / "work" / "edit_filter.txt"
    if destination.is_file() and graph_file.is_file() and graph_file.read_text(encoding="utf-8") == graph:
        print("Το work/edit.mp4 είναι ήδη ενήμερο.")
    else:
        result = run_cmd(
            [tool_exe("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-i", str(cut),
             "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(destination)]
        )
        require_ok(result, "κόψιμο φράσεων / εεε")
        graph_file.write_text(graph, encoding="utf-8")

    save_json(ROOT / "work" / "transcript_edit.json", {**payload, "words": kept_words, "trimmed": removed})
    total = sum(e - s for s, e, _ in removed)
    print(f"Κόψιμο: {len(removed)} κομμάτια, {total:.2f}s συνολικά.")
    for s, e, why in removed:
        print(f"  {s:7.2f}-{e:7.2f}  {why}")
    return {"removed": removed, "words": len(kept_words)}


def main() -> dict:
    return build()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Remove phrases and filler sounds.")
    parser.add_argument("--force-fillers", action="store_true")
    args = parser.parse_args()
    build(force_fillers=args.force_fillers)
