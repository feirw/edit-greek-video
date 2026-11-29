"""Read the source video with ffprobe and describe how it will be framed."""

from __future__ import annotations

import json

from common import require_ok, resolve_input, run_cmd, save_json, tool_exe, ROOT


def _rotation(stream: dict) -> float:
    tags = stream.get("tags") or {}
    if tags.get("rotate") not in (None, ""):
        return float(tags["rotate"])
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return float(side["rotation"])
    return 0.0


def probe_file(path) -> dict:
    ffprobe = tool_exe("ffprobe")
    result = run_cmd(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    require_ok(result, f"ffprobe {path.name}")
    payload = json.loads(result.stdout or "{}")
    video = next((s for s in payload.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in payload.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video is None:
        raise SystemExit(f"Το {path.name} δεν έχει εικόνα.")
    if audio is None:
        raise SystemExit(f"Το {path.name} δεν έχει ήχο, οπότε δεν γίνεται απομαγνητοφώνηση.")

    width = int(video["width"])
    height = int(video["height"])
    rotation = _rotation(video)
    turned = abs(int(round(rotation))) % 180 == 90
    display_w, display_h = (height, width) if turned else (width, height)
    rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or "30/1"
    num, _, den = rate.partition("/")
    fps = float(num) / float(den or 1)
    if fps <= 1 or fps > 120:
        fps = 30.0
    # iPhone VFR clips report an odd average (e.g. 32.33); the nominal r_frame_rate is the real grid.
    nominal_raw = video.get("r_frame_rate") or rate
    n_num, _, n_den = nominal_raw.partition("/")
    nominal = float(n_num) / float(n_den or 1) if float(n_den or 1) else fps
    if abs(nominal - fps) > 0.5 and 1 < nominal <= 60:
        fps = nominal
    duration = float(payload.get("format", {}).get("duration") or video.get("duration") or 0)
    info = {
        "path": str(path),
        "width": width,
        "height": height,
        "rotation": rotation,
        "display_width": display_w,
        "display_height": display_h,
        "fps": round(fps, 3),
        "duration": round(duration, 3),
        "video_duration": round(float(video.get("duration") or duration), 3),
        "audio_duration": round(float(audio.get("duration") or duration), 3),
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name"),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "channels": int(audio.get("channels") or 0),
        "is_9_16": abs((display_w / display_h) - (9 / 16)) < 0.04,
    }
    return info


def describe(info: dict) -> str:
    ratio = info["display_width"] / info["display_height"]
    framing = "9:16, κάθετο, έτοιμο για Reel." if info["is_9_16"] else (
        f"ΟΧΙ 9:16 (αναλογία {ratio:.3f}). Δεν κόβω κάδρο μέχρι να μου πεις: "
        "cover (γέμισμα με crop στο κέντρο) ή pad (μαύρες μπάρες)."
    )
    return (
        f"Ανάλυση αρχείου {info['width']}x{info['height']}, "
        f"εμφάνιση {info['display_width']}x{info['display_height']} "
        f"(rotation {info['rotation']:g}°), "
        f"{info['fps']} fps, διάρκεια {info['duration']:.2f}s, "
        f"ήχος {info['audio_codec']} {info['sample_rate']} Hz / {info['channels']} ch. "
        f"{framing}"
    )


def main() -> dict:
    from common import load_config

    info = probe_file(resolve_input(load_config()))
    save_json(ROOT / "work" / "probe.json", info)
    print(describe(info))
    return info


if __name__ == "__main__":
    main()
