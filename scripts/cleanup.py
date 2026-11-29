"""Light denoise, high-pass, and optional dead-air removal.

The original file is only read. The editable video is work/cut.mp4.
Silence is detected before the cut, and the transcript is made from the cut,
so subtitles stay in sync with what is rendered.
"""

from __future__ import annotations

import re
from pathlib import Path

from common import ROOT, load_config, require_ok, resolve_input, run_cmd, save_json, tool_exe


def _rotation_filter(rotation: float) -> str:
    value = int(round(rotation)) % 360
    # ffmpeg's transpose=1 is 90° clockwise, transpose=2 is 90° counter-clockwise.
    # Phone metadata of 90 means "rotate the stored frame 90° CCW to display it".
    if value == 90:
        return "transpose=2"
    if value == 270:
        return "transpose=1"
    if value == 180:
        return "hflip,vflip"
    return ""


def detect_silences(path: Path, highpass: float, noise_db: float, min_silence: float) -> list[tuple[float, float]]:
    ffmpeg = tool_exe("ffmpeg")
    result = run_cmd(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            f"highpass=f={highpass},silencedetect=noise={noise_db}dB:d={min_silence}",
            "-f",
            "null",
            "-",
        ]
    )
    # silencedetect writes to stderr and returns 0.
    if result.returncode != 0:
        require_ok(result, "εντοπισμός σιωπής")
    text = result.stderr or ""
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    pairs: list[tuple[float, float]] = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else None
        if end is None:
            continue
        if end > start:
            pairs.append((start, end))
    return pairs


def keep_intervals(
    duration: float,
    silences: list[tuple[float, float]],
    padding: float,
    min_silence: float,
) -> tuple[list[tuple[float, float]], list[dict]]:
    """Invert long silences, leaving `padding` seconds of quiet on each side."""
    removed: list[dict] = []
    cursor = 0.0
    keeps: list[list[float]] = []
    for start, end in silences:
        if end - start < min_silence:
            continue
        cut_start = min(max(start + padding, 0.0), duration)
        cut_end = max(min(end - padding, duration), 0.0)
        if cut_end - cut_start < 0.05:
            continue
        if cut_start > cursor:
            keeps.append([cursor, cut_start])
        removed.append(
            {
                "start": round(cut_start, 3),
                "end": round(cut_end, 3),
                "duration": round(cut_end - cut_start, 3),
            }
        )
        cursor = max(cursor, cut_end)
    if duration - cursor > 0.02:
        keeps.append([cursor, duration])
    if not keeps:
        keeps = [[0.0, duration]]

    # Drop isolated blips. A 0.2s spike between two pauses is almost always noise,
    # and keeping it makes a one-frame jump cut.
    merged = [[a, b] for a, b in keeps if (b - a) >= 0.28]
    if not merged:
        merged = [[0.0, duration]]
    kept_spans = [(round(a, 3), round(b, 3)) for a, b in merged]
    return kept_spans, removed


def _audio_filter(highpass: float, nr: float, available: set[str]) -> str:
    parts = [f"highpass=f={highpass}"]
    if "afftdn" in available:
        parts.append(f"afftdn=nr={nr}:nf=-45:tn=1")
    elif "anlmdn" in available:
        print("Το afftdn δεν υπάρχει σε αυτό το ffmpeg. Χρησιμοποιώ anlmdn.")
        parts.append("anlmdn=s=0.001:p=0.002")
    else:
        print("Δεν βρέθηκε φίλτρο denoise. Μένει μόνο το high-pass.")
    parts.append("aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo")
    return ",".join(parts)


def _filters(ffmpeg: str) -> set[str]:
    result = run_cmd([ffmpeg, "-hide_banner", "-filters"])
    names = set(re.findall(r"^\s*[A-Z.]+\s+(\w+)", result.stdout or "", flags=re.MULTILINE))
    return names


def render_cut(
    source: Path,
    destination: Path,
    keeps: list[tuple[float, float]],
    *,
    rotation: float,
    fps: float,
    highpass: float,
    nr: float,
    full_duration: float,
) -> None:
    ffmpeg = tool_exe("ffmpeg")
    available = _filters(ffmpeg)
    audio = _audio_filter(highpass, nr, available)
    rotate = _rotation_filter(rotation)
    single = (
        len(keeps) == 1
        and keeps[0][0] <= 0.02
        and abs(keeps[0][1] - full_duration) < 0.08
    )
    video_tail = ",".join(part for part in (rotate, "format=yuv420p", "setsar=1") if part)
    if single:
        graph = f"[0:v]{video_tail},fps={fps:.3f}[v];[0:a]{audio}[a]"
    else:
        # One decode. between() commas are escaped because they also separate filters.
        windows = "+".join(f"between(t\\,{start:.3f}\\,{end:.3f})" for start, end in keeps)
        graph = (
            # fps first: VFR sources need a constant grid or N/FRAME_RATE drifts from the audio.
            f"[0:v]fps={fps:.3f},select='{windows}',setpts=N/FRAME_RATE/TB,{video_tail}[v];"
            f"[0:a]{audio},aselect='{windows}',asetpts=N/SR/TB[a]"
        )

    script = ROOT / "work" / "cut_filter.txt"
    if (
        destination.is_file()
        and destination.stat().st_size > 1_000_000
        and script.is_file()
        and script.read_text(encoding="utf-8") == graph
    ):
        print("Το work/cut.mp4 είναι ήδη ενήμερο, δεν το ξαναφτιάχνω.")
        return
    script.write_text(graph, encoding="utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # ffmpeg 9 dropped -filter_complex_script. The graph is passed directly.
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-noautorotate",
        "-i",
        str(source),
        "-filter_complex",
        graph,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-metadata:s:v:0",
        "rotate=0",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    print("Κόβω σιωπές και καθαρίζω τον ήχο...")
    result = run_cmd(cmd)
    require_ok(result, "δημιουργία του work/cut.mp4")


def _load_face_cascade():
    """OpenCV 5 no longer ships the Haar file, so we keep a local copy."""
    import cv2

    local = ROOT / "assets" / "haarcascade_frontalface_default.xml"
    if not local.is_file():
        print("Λείπει το Haar cascade. Τα αυτοκόλλητα θα χρησιμοποιήσουν safe περιοχές.")
        return None
    if not hasattr(cv2, "CascadeClassifier"):
        print("Αυτή η έκδοση OpenCV δεν έχει ανίχνευση προσώπου. Χρησιμοποιώ safe περιοχές.")
        return None
    cascade = cv2.CascadeClassifier(str(local))
    if cascade.empty():
        print("Το Haar cascade δεν διαβάζεται. Συνεχίζω χωρίς ανίχνευση προσώπου.")
        return None
    return cascade


def detect_face(video: Path) -> dict | None:
    """Sample a few frames and return a normalized face box, or None."""
    try:
        import cv2
    except ImportError:
        print("Το OpenCV δεν είναι διαθέσιμο. Θα χρησιμοποιήσω τις safe περιοχές του config.")
        return None
    cascade = _load_face_cascade()
    if cascade is None:
        return None
    sample_dir = ROOT / "work" / "face_samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.jpg"):
        old.unlink()
    ffmpeg = tool_exe("ffmpeg")
    result = run_cmd(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(video),
            "-vf",
            "fps=1/2,scale=480:-2",
            "-frames:v",
            "12",
            str(sample_dir / "f%02d.jpg"),
        ]
    )
    if result.returncode != 0:
        print("Δεν μπόρεσα να βγάλω καρέ για ανίχνευση προσώπου.")
        return None
    boxes: list[tuple[float, float, float, float]] = []
    for image_path in sorted(sample_dir.glob("*.jpg")):
        frame = cv2.imread(str(image_path))
        if frame is None:
            continue
        height, width = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(48, 48))
        if len(found) == 0:
            continue
        x, y, w, h = max(found, key=lambda box: box[2] * box[3])
        boxes.append((x / width, y / height, w / width, h / height))
    if not boxes:
        return None
    boxes.sort(key=lambda box: box[2] * box[3])
    median = boxes[len(boxes) // 2]
    # Pad the box so a sticker cannot sit on the edge of the face.
    x, y, w, h = median
    pad_x, pad_y = w * 0.18, h * 0.18
    x = max(0.0, x - pad_x)
    y = max(0.0, y - pad_y)
    w = min(1.0 - x, w + pad_x * 2)
    h = min(1.0 - y, h + pad_y * 2)
    return {
        "x": round(x, 4),
        "y": round(y, 4),
        "w": round(w, 4),
        "h": round(h, 4),
        "samples": len(boxes),
    }


def main() -> dict:
    cfg = load_config()
    source = resolve_input(cfg)
    probe = json_probe()
    cuts_cfg = cfg["cuts"]
    audio_cfg = cfg["audio"]
    destination = ROOT / "work" / "cut.mp4"
    silences: list[tuple[float, float]] = []
    removed: list[dict] = []
    if cuts_cfg.get("enabled", True):
        silences = detect_silences(
            source,
            float(audio_cfg["highpass_hz"]),
            float(cuts_cfg["noise_db"]),
            float(cuts_cfg["min_silence"]),
        )
        keeps, removed = keep_intervals(
            float(probe["duration"]),
            silences,
            float(cuts_cfg["padding"]),
            float(cuts_cfg["min_silence"]),
        )
    else:
        keeps = [(0.0, float(probe["duration"]))]
        print("Τα jump cuts είναι κλειστά (cuts.enabled: false). Καθαρίζω μόνο τον ήχο.")

    # Log the gaps that are actually missing from the output, including dropped blips.
    removed = []
    cursor = 0.0
    for start, end in keeps:
        if start - cursor >= 0.05:
            removed.append(
                {
                    "start": round(cursor, 3),
                    "end": round(start, 3),
                    "duration": round(start - cursor, 3),
                }
            )
        cursor = end
    tail = float(probe["duration"]) - cursor
    if tail >= 0.05:
        removed.append({"start": round(cursor, 3), "end": round(float(probe["duration"]), 3), "duration": round(tail, 3)})

    render_cut(
        source,
        destination,
        keeps,
        rotation=float(probe["rotation"]),
        fps=float(probe["fps"]),
        highpass=float(audio_cfg["highpass_hz"]),
        nr=float(audio_cfg["afftdn_nr"]),
        full_duration=float(probe["duration"]),
    )
    face = None
    mode = str(cfg.get("face_on_camera", "auto")).lower()
    if mode != "no":
        face = detect_face(destination)
    report = {
        "enabled": bool(cuts_cfg.get("enabled", True)),
        "source": str(source),
        "output": str(destination),
        "silences_found": [{"start": round(a, 3), "end": round(b, 3)} for a, b in silences],
        "removed": removed,
        "kept": [{"start": a, "end": b} for a, b in keeps],
        "total_removed": round(sum(item["duration"] for item in removed), 3),
        "face": face,
    }
    save_json(ROOT / "work" / "cuts.json", report)
    if removed:
        print(f"Αφαιρέθηκαν {len(removed)} κενά, σύνολο {report['total_removed']:.2f}s:")
        for item in removed:
            print(f"  {item['start']:.2f}s – {item['end']:.2f}s ({item['duration']:.2f}s)")
        if report["total_removed"] > float(probe["duration"]) * 0.35:
            print("Προσοχή: κόπηκε πάνω από το 35% του βίντεο. Αν κόπηκε ομιλία, βάλτε cuts.enabled: false και ξανατρέξτε.")
    else:
        print("Δεν βρέθηκε σιωπή πάνω από το όριο. Ο ήχος απλώς καθαρίστηκε.")
    if face:
        print(
            f"Πρόσωπο: ναι, περίπου x={face['x']:.2f} y={face['y']:.2f} "
            f"w={face['w']:.2f} h={face['h']:.2f} ({face['samples']} καρέ)."
        )
    elif mode == "no":
        print("Πρόσωπο: το config λέει όχι, δεν κρατάω περιοχή προσώπου.")
    else:
        print("Πρόσωπο: δεν εντοπίστηκε με σιγουριά. Τα αυτοκόλλητα θα μείνουν στις safe περιοχές.")
    # One frame so a human can confirm the video is upright before the edit continues.
    preview = ROOT / "work" / "orientation.jpg"
    run_cmd(
        [
            tool_exe("ffmpeg"),
            "-y",
            "-hide_banner",
            "-ss",
            "0.8",
            "-i",
            str(destination),
            "-frames:v",
            "1",
            str(preview),
        ]
    )
    return report


def json_probe() -> dict:
    from common import load_json

    path = ROOT / "work" / "probe.json"
    if not path.is_file():
        from probe import main as probe_main

        return probe_main()
    data = load_json(path)
    if not isinstance(data, dict):
        raise SystemExit("Το work/probe.json είναι χαλασμένο. Σβήσ' το και ξανατρέξε.")
    return data


if __name__ == "__main__":
    main()
