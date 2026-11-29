"""Greek transcription with faster-whisper.

The transcript is cached in work/transcript.json. Re-rendering does not
transcribe again unless --force is passed or the cut video changed.
"""

from __future__ import annotations

import os
from pathlib import Path

from common import ROOT, load_config, load_json, save_json
from greektext import parse_glossary, postprocess_words, realign, review_text, parse_review

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _source_signature(path: Path, glossary: Path, model: str) -> dict:
    stat = path.stat()
    gloss = glossary.stat().st_mtime if glossary.is_file() else 0
    return {
        "source": str(path),
        "source_mtime": stat.st_mtime,
        "source_size": stat.st_size,
        "glossary_mtime": gloss,
        "model": model,
    }


def _initial_prompt(glossary: Path) -> str:
    terms: list[str] = []
    for canonical, _aliases in parse_glossary(glossary):
        if canonical not in terms:
            terms.append(canonical)
    prompt = "Τεχνικοί όροι: " + ", ".join(terms)
    return prompt[:700]


def _choose_model(cfg: dict) -> tuple[str, str, str]:
    whisper = cfg["whisper"]
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            print("Βρέθηκε CUDA. Μοντέλο:", whisper["model_gpu"])
            return whisper["model_gpu"], "cuda", whisper.get("compute_type_gpu", "float16")
    except Exception as exc:
        print(f"Έλεγχος GPU απέτυχε ({exc}). Συνεχίζω σε CPU.")
    print("Χωρίς GPU. Μοντέλο:", whisper["model_cpu"], "/", whisper.get("compute_type_cpu", "int8"))
    return whisper["model_cpu"], "cpu", whisper.get("compute_type_cpu", "int8")


def _cache_ok(cache: dict, signature: dict, force: bool) -> bool:
    if force or not cache:
        return False
    for key, value in signature.items():
        if cache.get(key) != value:
            return False
    return bool(cache.get("words"))


def transcribe(force: bool = False) -> dict:
    cfg = load_config()
    cut = ROOT / "work" / "cut.mp4"
    if not cut.is_file():
        raise SystemExit("Λείπει το work/cut.mp4. Τρέξε πρώτα τον καθαρισμό ήχου.")
    glossary = ROOT / "glossary.txt"
    model_name, device, compute = _choose_model(cfg)
    signature = _source_signature(cut, glossary, model_name)
    cache_path = ROOT / "work" / "transcript.json"
    if cache_path.is_file() and not force:
        existing = load_json(cache_path)
        if isinstance(existing, dict) and existing.get("reviewed"):
            print("Υπάρχει ήδη διορθωμένο transcript. Δεν το ξαναγράφω. Χρησιμοποίησε --force-transcribe αν το θέλεις από την αρχή.")
            return existing
        if isinstance(existing, dict) and _cache_ok(existing, signature, force=False):
            print("Χρησιμοποιώ το αποθηκευμένο transcript (work/transcript.json).")
            return existing

    # PyAV 19 removed the metadata_errors argument that faster-whisper 1.2 still passes.
    import av

    if not getattr(av.open, "_edit_greek_wrapped", False):
        _av_open = av.open

        def _open_compat(*args, **kwargs):
            kwargs.pop("metadata_errors", None)
            return _av_open(*args, **kwargs)

        _open_compat._edit_greek_wrapped = True
        av.open = _open_compat

    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise SystemExit(
            "Λείπει το faster-whisper. Από το venv τρέξε:\n"
            "  .\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt"
        ) from exc

    whisper = cfg["whisper"]
    threads = os.cpu_count() or 4
    print(f"Φόρτωση μοντέλου {model_name} ({device}, {compute}). Την πρώτη φορά κατεβαίνει και παίρνει ώρα.")
    model = WhisperModel(
        model_name,
        device=device,
        compute_type=compute,
        cpu_threads=threads,
        download_root=str(ROOT / "work" / "models"),
    )
    segments, info = model.transcribe(
        str(cut),
        language=whisper.get("language", "el"),
        task="transcribe",
        word_timestamps=True,
        vad_filter=bool(whisper.get("vad_filter", True)),
        vad_parameters={
            "min_silence_duration_ms": int(whisper.get("vad_min_silence_ms", 500)),
            "speech_pad_ms": 250,
        },
        condition_on_previous_text=bool(whisper.get("condition_on_previous_text", False)),
        initial_prompt=_initial_prompt(glossary),
        beam_size=int(whisper.get("beam_size", 5)),
        temperature=0.0,
        compression_ratio_threshold=2.4,
        no_speech_threshold=0.6,
    )
    raw_words: list[dict] = []
    previous_text = ""
    skipped = 0
    for segment in segments:
        chunk: list[dict] = []
        for word in segment.words or []:
            token = (word.word or "").strip()
            if not token:
                continue
            start = float(word.start if word.start is not None else segment.start)
            end = float(word.end if word.end is not None else segment.end)
            if end < start:
                end = start + 0.05
            chunk.append(
                {
                    "word": token,
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "probability": round(float(word.probability or 0), 3),
                }
            )
        if not chunk:
            continue
        text = " ".join(item["word"] for item in chunk)
        average = sum(item["probability"] for item in chunk) / len(chunk)
        # Exact low-confidence repeats are the usual silence hallucination.
        if text == previous_text and average < 0.6:
            skipped += 1
            continue
        previous_text = text
        raw_words.extend(chunk)
        print(f"  [{chunk[0]['start']:6.2f}] {text}")

    if not raw_words:
        raise SystemExit("Η απομαγνητοφώνηση βγήκε άδεια. Έλεγξε ότι το βίντεο έχει ομιλία.")

    words = postprocess_words(
        raw_words,
        glossary,
        uncertain_probability=float(whisper.get("uncertain_probability", 0.55)),
        numbers=bool(whisper.get("numbers_as_digits", True)),
    )
    payload = {
        **signature,
        "reviewed": False,
        "device": device,
        "compute_type": compute,
        "language": info.language,
        "language_probability": round(float(info.language_probability or 0), 3),
        "skipped_repeats": skipped,
        "raw_words": raw_words,
        "words": words,
    }
    save_json(cache_path, payload)
    review = ROOT / "work" / "transcript_review.txt"
    review.write_text(review_text(words), encoding="utf-8")
    uncertain = sum(1 for word in words if word.get("uncertain"))
    print(f"Απομαγνητοφώνηση: {len(words)} λέξεις, {uncertain} αβέβαιες, {skipped} επαναλήψεις αγνοήθηκαν.")
    print(f"Γλώσσα που αναγνώρισε το μοντέλο: {info.language} ({info.language_probability:.2f}).")
    return payload


def apply_review(path: Path | None = None) -> dict:
    """Re-align the corrected review text onto the existing word timings."""
    cache_path = ROOT / "work" / "transcript.json"
    if not cache_path.is_file():
        raise SystemExit("Δεν υπάρχει transcript για διόρθωση.")
    payload = load_json(cache_path)
    if not isinstance(payload, dict) or not payload.get("words"):
        raise SystemExit("Το transcript είναι άδειο.")
    review_path = path or (ROOT / "work" / "transcript_review.txt")
    if not review_path.is_file():
        raise SystemExit(f"Λείπει το {review_path}.")
    tokens = parse_review(review_path.read_text(encoding="utf-8"))
    if not tokens:
        raise SystemExit("Το αρχείο διόρθωσης δεν έχει κείμενο.")
    payload["words"] = realign(payload["words"], tokens)
    payload["reviewed"] = True
    save_json(cache_path, payload)
    review_path.write_text(review_text(payload["words"]), encoding="utf-8")
    print(f"Εφάρμοσα τις διορθώσεις σε {len(payload['words'])} λέξεις και κράτησα τους χρόνους.")
    return payload


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Transcribe work/cut.mp4 in Greek.")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--apply-review", action="store_true")
    args = parser.parse_args()
    if args.apply_review:
        apply_review()
    else:
        transcribe(force=args.force)
