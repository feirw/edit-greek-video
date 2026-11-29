"""Measure the finished reel and pull frames for a visual check."""

from __future__ import annotations

import re
from pathlib import Path

from common import ROOT, edit_transcript, load_json, require_ok, run_cmd, save_json, tool_exe
from probe import probe_file


def _loudness(path: Path) -> dict:
    ffmpeg = tool_exe("ffmpeg")
    result = run_cmd(
        [ffmpeg, "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"]
    )
    text = result.stderr or ""
    integrated = re.findall(r"I:\s*(-?[0-9.]+)\s*LUFS", text)
    peaks = re.findall(r"Peak:\s*(-?[0-9.]+)\s*dBFS", text)
    true_peaks = re.findall(r"True peak:\s*(-?[0-9.]+)\s*dBFS", text)
    if not integrated:
        require_ok(result, "μέτρηση loudness")
        raise SystemExit("Δεν διάβασα LUFS από το ebur128.")
    return {
        "integrated_lufs": float(integrated[-1]),
        "peak_db": float(peaks[-1]) if peaks else None,
        "true_peak_db": float(true_peaks[-1]) if true_peaks else None,
    }


def _frame_times(duration: float) -> list[float]:
    times = {0.4, min(1.0, duration / 2), duration / 2, max(0.2, duration - 0.4)}
    srt = ROOT / "output" / "subtitles.srt"
    if srt.is_file():
        stamps = re.findall(r"(\d+):(\d+):(\d+),(\d+)", srt.read_text(encoding="utf-8"))
        for index, stamp in enumerate(stamps):
            if index % 2 == 0 and index % 8 == 0:
                hours, minutes, seconds, millis = (int(part) for part in stamp)
                times.add(hours * 3600 + minutes * 60 + seconds + millis / 1000 + 0.05)
    plan_path = ROOT / "work" / "edit_plan.json"
    if plan_path.is_file():
        plan = load_json(plan_path)
        if isinstance(plan, dict):
            for event in plan.get("events", []):
                if event["type"] in {"overlay", "zoom"}:
                    times.add(float(event["time"]) + 0.2)
    ordered = sorted(t for t in times if 0 <= t < duration - 0.05)
    if len(ordered) > 10:
        step = len(ordered) / 10
        ordered = [ordered[int(i * step)] for i in range(10)]
    return ordered[:10]


def extract_frames(video: Path) -> list[str]:
    info = probe_file(video)
    folder = ROOT / "work" / "qa"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.jpg"):
        old.unlink()
    ffmpeg = tool_exe("ffmpeg")
    saved = []
    for index, moment in enumerate(_frame_times(float(info["duration"])), start=1):
        destination = folder / f"frame_{index:02d}.jpg"
        result = run_cmd(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-ss",
                f"{moment:.3f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-update",
                "1",
                str(destination),
            ]
        )
        require_ok(result, f"καρέ στο {moment:.2f}s")
        saved.append(str(destination.relative_to(ROOT)))
    return saved


def check(video: Path) -> dict:
    info = probe_file(video)
    loud = _loudness(video)
    transcript = load_json(edit_transcript())
    words = transcript["words"] if isinstance(transcript, dict) else []
    last_word = float(words[-1]["end"]) if words else 0
    av_gap = abs(float(info.get("video_duration", info["duration"])) - float(info.get("audio_duration", info["duration"])))
    report = {
        "file": str(video),
        "width": info["display_width"],
        "height": info["display_height"],
        "fps": info["fps"],
        "duration": info["duration"],
        "last_word_end": last_word,
        "subtitle_within_video": last_word <= float(info["duration"]) + 0.15,
        "loudness": loud,
        "frames": extract_frames(video),
    }
    # Audio and video durations come from the same container; flag a real mismatch
    # by reading both stream durations when ffprobe provides them.
    report["av_note"] = "ίδιο container, δεν υπάρχει ξεχωριστό shift ήχου" if av_gap < 0.2 else "έλεγξε A/V"
    save_json(ROOT / "work" / "qa_report.json", report)
    lufs = loud["integrated_lufs"]
    peak = loud["true_peak_db"] if loud["true_peak_db"] is not None else loud["peak_db"]
    print(
        f"QA: {info['display_width']}x{info['display_height']}, {info['duration']:.2f}s, "
        f"{lufs:.1f} LUFS, peak {peak} dB. Καρέ: {len(report['frames'])}."
    )
    if abs(lufs + 14) > 1.5 or (peak is not None and peak > -1.0):
        print("Η ένταση είναι εκτός στόχου (-14 LUFS / peak κάτω από -1.5). Θέλει δεύτερο πέρασμα loudnorm.")
    if not report["subtitle_within_video"]:
        print("Η τελευταία λέξη τελειώνει μετά το βίντεο. Οι υπότιτλοι θέλουν διόρθωση.")
    return report


def main() -> dict:
    video = ROOT / "output" / "final_reel.mp4"
    if not video.is_file():
        raise SystemExit("Δεν υπάρχει output/final_reel.mp4.")
    return check(video)


if __name__ == "__main__":
    main()
