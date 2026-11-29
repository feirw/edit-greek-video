"""Burn zoom, stickers, subtitles and sound effects into the final reel.

Zoom is a scale+crop expression so the subtitles stay a fixed size on top.
Paths in the filter graph are relative to the project root.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from common import ROOT, edit_video, load_config, load_json, require_ok, run_cmd, tool_exe
from probe import probe_file


def _db_to_gain(db: float) -> float:
    return 10 ** (db / 20)


def _zoom_piece(start: float, attack: float, hold: float, release: float, z0: float, z1: float) -> tuple[float, float, str]:
    """Smoothstep from z0 to z1, hold, then ease back. Commas are already escaped."""
    t1 = start + attack
    t2 = t1 + hold
    t3 = t2 + release
    rise_u = f"((t-{start:.3f})/{attack:.3f})"
    fall_u = f"((t-{t2:.3f})/{release:.3f})"
    rise = f"({z0:.4f}+({z1 - z0:.4f})*{rise_u}*{rise_u}*(3-2*{rise_u}))"
    fall = f"({z1:.4f}+({z0 - z1:.4f})*{fall_u}*{fall_u}*(3-2*{fall_u}))"
    inner = f"if(lt(t\\,{t1:.3f})\\,{rise}\\,if(lt(t\\,{t2:.3f})\\,{z1:.4f}\\,{fall}))"
    return start, t3, inner


def zoom_expression(events: list[dict], rest: float) -> str:
    expr = f"{rest:.4f}"
    for event in reversed([item for item in events if item["type"] == "zoom"]):
        params = event["params"]
        start, end, inner = _zoom_piece(
            float(event["time"]),
            float(params["attack"]),
            float(params["hold"]),
            float(params["release"]),
            float(params.get("rest", rest)),
            float(params["target"]),
        )
        expr = f"if(between(t\\,{start:.3f}\\,{end:.3f})\\,{inner}\\,{expr})"
    return expr


def _image_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as image:
        return image.size


def _pop_factor(moment: float, pop: float) -> float:
    """0 -> 110% -> 100% over `pop` seconds, then hold."""
    grow = min(0.18, pop * 0.6)
    if moment <= 0:
        return 0.02
    if moment < grow:
        return max(0.02, (moment / grow) * 1.10)
    if moment < pop and pop > grow:
        return 1.10 - (moment - grow) / (pop - grow) * 0.10
    return 1.0


def _prerender_sticker(source: Path, destination: Path, box_w: int, box_h: int, duration: float, fps: float, pop: float) -> tuple[int, int]:
    """Bake the pop and fade into a constant-size clip.

    ffmpeg cannot change a sticker's scale every frame and then fade it.
    The clip stays one size, so the overlay filter does not reset.
    """
    from PIL import Image

    image = Image.open(source).convert("RGBA")
    canvas_w = int(box_w * 1.16) + 2
    canvas_h = int(box_h * 1.16) + 2
    canvas_w += canvas_w % 2
    canvas_h += canvas_h % 2
    frames = max(2, int(round(duration * fps)))
    folder = destination.parent / f"{destination.stem}_frames"
    if folder.exists():
        for old in folder.glob("*.png"):
            old.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(frames):
        moment = index / fps
        factor = _pop_factor(moment, pop)
        alpha = 1.0
        if moment < 0.06:
            alpha = moment / 0.06
        tail = duration - moment
        if tail < 0.18:
            alpha = min(alpha, max(0.0, tail / 0.18))
        width = max(2, int(box_w * factor))
        height = max(2, int(box_h * factor))
        resized = image.resize((width, height), Image.Resampling.LANCZOS)
        if alpha < 0.999:
            red, green, blue, band = resized.split()
            band = band.point(lambda pixel, gain=alpha: int(pixel * gain))
            resized = Image.merge("RGBA", (red, green, blue, band))
        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        canvas.paste(resized, ((canvas_w - width) // 2, (canvas_h - height) // 2), resized)
        canvas.save(folder / f"{index:03d}.png")
    ffmpeg = tool_exe("ffmpeg")
    result = run_cmd(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-framerate",
            f"{fps:.3f}",
            "-i",
            str(folder / "%03d.png"),
            "-c:v",
            "qtrle",
            "-pix_fmt",
            "argb",
            str(destination),
        ]
    )
    require_ok(result, f"αυτοκόλλητο {source.name}")
    return canvas_w, canvas_h


def _sfx_duration(path: Path) -> float:
    ffprobe = tool_exe("ffprobe")
    result = run_cmd(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]
    )
    try:
        return max(0.05, float((result.stdout or "").strip()))
    except ValueError:
        return 0.4


def build_graph(
    *,
    cfg: dict,
    events: list[dict],
    width: int,
    height: int,
    fps: float,
    duration: float,
    sfx_inputs: list[dict],
    overlay_inputs: list[dict],
    preview: bool,
) -> str:
    rest = float(cfg["zoom"]["rest"])
    zoom = zoom_expression(events, rest)
    shakes = [event for event in events if event["type"] == "shake"]
    jitter = "0"
    for shake in shakes:
        end = float(shake["time"]) + float(shake["duration"])
        pixels = int(shake.get("params", {}).get("pixels", 10))
        jitter = f"if(between(t\\,{shake['time']:.3f}\\,{end:.3f})\\,{pixels}*sin(70*t)\\,{jitter})"
    crop_x = f"(in_w-{width})/2+({jitter})"
    crop_y = f"(in_h-{height})/2"
    parts = [
        (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"scale=w='trunc({width}*({zoom})/2)*2':h='trunc({height}*({zoom})/2)*2':eval=frame,"
            f"crop={width}:{height}:{crop_x}:{crop_y},"
            f"fps={fps:.3f},format=yuv420p,setsar=1[v0]"
        )
    ]
    label = "v0"
    extras = cfg.get("extras", {})
    if extras.get("progress_bar"):
        parts.append(
            f"[{label}]drawbox=x=0:y=10:w='min(iw\\,iw*t/{max(duration, 0.1):.3f})':h=8:"
            f"color=white@0.85:t=fill[vbar]"
        )
        label = "vbar"
    for flash in [event for event in events if event["type"] == "flash"]:
        end = float(flash["time"]) + float(flash["duration"])
        nxt = f"vflash{int(flash['time'] * 100)}"
        parts.append(
            f"[{label}]drawbox=x=0:y=0:w=iw:h=ih:color=white@0.28:t=fill:"
            f"enable='between(t\\,{flash['time']:.3f}\\,{end:.3f})'[{nxt}]"
        )
        label = nxt
    if extras.get("glitch"):
        for event in events:
            if event["type"] != "zoom" or event["params"].get("mode") != "in":
                continue
            # Only the occasional topic-level zoom gets a one-frame chroma shift.
            if event["time"] < 1:
                continue
            nxt = f"vglitch{int(event['time'] * 100)}"
            end = float(event["time"]) + 0.06
            parts.append(
                f"[{label}]rgbashift=rh=16:bh=-16:enable='between(t\\,{event['time']:.3f}\\,{end:.3f})'[{nxt}]"
            )
            label = nxt
            break
    for index, overlay in enumerate(overlay_inputs):
        start = float(overlay["time"])
        end = start + float(overlay["duration"])
        input_index = overlay["input_index"]
        sticker = f"st{index}"
        nxt = f"v{index + 1}"
        x = int(overlay["params"]["x"])
        y = int(overlay["params"]["y"])
        parts.append(f"[{input_index}:v]format=rgba,setpts=PTS-STARTPTS+{start:.3f}/TB[{sticker}]")
        parts.append(
            f"[{label}][{sticker}]overlay=x={x}:y={y}:"
            f"enable='between(t\\,{start:.3f}\\,{end:.3f})':eof_action=pass:format=auto[{nxt}]"
        )
        label = nxt
    parts.append(f"[{label}]subtitles='work/subtitles.ass':fontsdir='assets/fonts':charenc=UTF-8[vout]")

    volume = _db_to_gain(float(cfg["sfx"]["volume_db"]))
    fade_in = float(cfg["sfx"]["fade_in"])
    fade_out = float(cfg["sfx"]["fade_out"])
    # Optional extra denoise on the voice track at render time (SFX stay clean).
    highpass = float(cfg["audio"].get("highpass_hz", 80) or 80)
    nr = float(cfg["audio"].get("afftdn_nr", 0) or 0)
    voice_tail = "aformat=sample_rates=48000:channel_layouts=stereo"
    if nr > 0:
        voice_tail = (
            f"highpass=f={highpass:.0f},afftdn=nr={nr:.1f}:nf=-50:tn=1,{voice_tail}"
        )
    loud = (
        f"loudnorm=I={cfg['audio']['loudness_i']}:TP={cfg['audio']['loudness_tp']}:"
        f"LRA={cfg['audio']['loudness_lra']}"
    )
    if not sfx_inputs:
        audio = f"[0:a]{voice_tail},{loud}[aout]"
    else:
        chains = [f"[0:a]{voice_tail}[voice]"]
        mix = "[voice]"
        for index, sfx in enumerate(sfx_inputs):
            gain = _db_to_gain(float(sfx["params"].get("volume_db", cfg["sfx"]["volume_db"])))
            length = max(0.08, float(sfx["length"]))
            fade_start = max(0.02, length - fade_out)
            delay = int(round(float(sfx["time"]) * 1000))
            chains.append(
                f"[{sfx['input_index']}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"volume={gain:.4f},afade=t=in:st=0:d={fade_in:.3f},"
                f"afade=t=out:st={fade_start:.3f}:d={fade_out:.3f},adelay={delay}|{delay}[sfx{index}]"
            )
            mix += f"[sfx{index}]"
        chains.append(
            f"{mix}amix=inputs={1 + len(sfx_inputs)}:duration=first:dropout_transition=0:normalize=0[mixed]"
        )
        chains.append(f"[mixed]{loud}[aout]")
        audio = ";".join(chains)
        _ = volume  # default gain lives on each event; kept for readability of the dB helper
    if preview:
        pass
    return ";".join(parts + [audio])


def render(preview: bool = False) -> Path:
    cfg = load_config()
    plan_path = ROOT / "work" / "edit_plan.json"
    ass_path = ROOT / "work" / "subtitles.ass"
    cut = edit_video()
    if not plan_path.is_file():
        raise SystemExit("Λείπει το work/edit_plan.json.")
    if not ass_path.is_file():
        raise SystemExit("Λείπει το work/subtitles.ass.")
    if not cut.is_file():
        raise SystemExit("Λείπει το work/cut.mp4.")
    plan = load_json(plan_path)
    events = plan["events"] if isinstance(plan, dict) else None
    if not isinstance(events, list):
        raise SystemExit("Το edit_plan.json δεν έχει λίστα events.")
    info = probe_file(cut)
    export = cfg["export"]
    if preview:
        width = int(export["preview_width"])
        height = int(export["preview_height"])
        crf = int(export["preview_crf"])
        preset = export["preview_preset"]
        destination = ROOT / "output" / "preview.mp4"
    else:
        width = int(export["width"])
        height = int(export["height"])
        crf = int(export["crf"])
        preset = export["preset"]
        destination = ROOT / "output" / "final_reel.mp4"
    ratio = info["display_width"] / info["display_height"]
    if abs(ratio - 9 / 16) >= 0.04 and not export.get("fit"):
        raise SystemExit(
            "Το κομμένο βίντεο δεν είναι 9:16. Βάλε export.fit: cover ή pad στο config.yaml πριν το render."
        )
    fps = float(export["fps"] or info["fps"] or 30)
    # Scale sticker coordinates when the preview frame is smaller than 1080x1920.
    scale_x = width / int(export["width"])
    scale_y = height / int(export["height"])
    ffmpeg = tool_exe("ffmpeg")
    cmd = [ffmpeg, "-y", "-hide_banner"]
    if preview:
        cmd += ["-t", str(export["preview_seconds"])]
    cmd += ["-i", str(cut)]
    sfx_inputs = []
    overlay_inputs = []
    next_index = 1
    for event in events:
        if event["type"] != "sfx" or not event.get("asset"):
            continue
        path = ROOT / event["asset"]
        if not path.is_file():
            print(f"Παράλειψη SFX, δεν υπάρχει το αρχείο: {event['asset']}")
            continue
        if preview and float(event["time"]) > float(export["preview_seconds"]):
            continue
        cmd += ["-i", str(path)]
        sfx_inputs.append({**event, "input_index": next_index, "length": _sfx_duration(path)})
        next_index += 1
    for event in events:
        if event["type"] != "overlay" or not event.get("asset"):
            continue
        path = ROOT / event["asset"]
        if not path.is_file():
            print(f"Παράλειψη αυτοκόλλητου, δεν υπάρχει το αρχείο: {event['asset']}")
            continue
        if preview and float(event["time"]) > float(export["preview_seconds"]):
            continue
        box_w, box_h = _image_size(path)
        # fit=height (or explicit height) makes landscape screenshots taller on screen.
        target_h = event["params"].get("height")
        fit = str(event["params"].get("fit") or "").lower()
        if target_h or fit == "height":
            draw_h = int(float(target_h or event["params"]["size"]) * scale_y)
            draw_w = max(2, int(draw_h * box_w / box_h))
            # Keep top-left overlays from spanning the full frame width.
            max_w = int(cfg["export"]["width"] * scale_x * 0.68)
            if draw_w > max_w:
                draw_w = max_w
                draw_h = max(2, int(draw_w * box_h / box_w))
        else:
            side = int(event["params"]["size"] * scale_x)
            # Keep the source aspect inside the requested box.
            if box_w >= box_h:
                draw_w, draw_h = side, max(2, int(side * box_h / box_w))
            else:
                draw_h, draw_w = side, max(2, int(side * box_w / box_h))
        params = dict(event["params"])
        clip = ROOT / "work" / "stickers" / f"sticker_{next_index}.mov"
        clip.parent.mkdir(parents=True, exist_ok=True)
        canvas_w, canvas_h = _prerender_sticker(
            path,
            clip,
            draw_w,
            draw_h,
            float(event["duration"]),
            fps,
            float(params.get("pop", 0.30)),
        )
        # The plan stores the top-left of the resting sticker. The clip is a
        # larger transparent canvas so the 110% pop stays inside it.
        params["x"] = int(params["x"] * scale_x - (canvas_w - draw_w) / 2)
        params["y"] = int(params["y"] * scale_y - (canvas_h - draw_h) / 2)
        cmd += ["-i", str(clip)]
        overlay_inputs.append({**event, "params": params, "input_index": next_index, "box": (draw_w, draw_h)})
        next_index += 1
    graph = build_graph(
        cfg=cfg,
        events=events,
        width=width,
        height=height,
        fps=fps,
        duration=float(info["duration"]),
        sfx_inputs=sfx_inputs,
        overlay_inputs=overlay_inputs,
        preview=preview,
    )
    script = ROOT / "work" / "render_filter.txt"
    script.write_text(graph, encoding="utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    cmd += [
        "-filter_complex",
        graph,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
        "-preset",
        preset,
        "-c:a",
        "aac",
        "-b:a",
        export["audio_bitrate"],
        "-ar",
        str(export["audio_rate"]),
        "-r",
        f"{fps:.3f}",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    print("Render preview..." if preview else "Τελικό render...")
    result = run_cmd(cmd)
    require_ok(result, "render")
    if not preview:
        _second_loudness_pass(destination, cfg)
    print(f"Έτοιμο: {destination}")
    return destination


def _second_loudness_pass(path: Path, cfg: dict) -> None:
    """One-pass loudnorm after amix lands ~2 LU low; measure and re-apply linearly (video copied)."""
    audio = cfg["audio"]
    export = cfg["export"]
    target = f"I={audio['loudness_i']}:TP={audio['loudness_tp']}:LRA={audio['loudness_lra']}"
    ffmpeg = tool_exe("ffmpeg")
    probe = run_cmd(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-vn",
         "-af", f"loudnorm={target}:print_format=json", "-f", "null", "-"]
    )
    text = probe.stderr or ""
    start = text.rfind("{")
    if start < 0:
        print("Δεν μέτρησα loudness για δεύτερο πέρασμα. Μένει όπως είναι.")
        return
    measured = json.loads(text[start:text.rfind("}") + 1])
    if abs(float(measured["input_i"]) - float(audio["loudness_i"])) <= 0.5:
        return
    temp = path.with_name(path.stem + "_loud" + path.suffix)
    result = run_cmd(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path), "-c:v", "copy",
         "-af",
         f"loudnorm={target}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
         f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
         f"offset={measured['target_offset']}:linear=true",
         "-c:a", "aac", "-b:a", export["audio_bitrate"], "-ar", str(export["audio_rate"]),
         "-movflags", "+faststart", str(temp)]
    )
    require_ok(result, "δεύτερο πέρασμα loudness")
    try:
        temp.replace(path)
    except PermissionError:
        # The editor may hold the file open on Windows; overwriting in place usually still works.
        try:
            shutil.copyfile(temp, path)
            temp.unlink()
        except PermissionError:
            print(f"Το {path.name} είναι ανοιχτό κάπου. Το τελικό αρχείο είναι το {temp.name}.")


def check_filters() -> None:
    """Render one second of black with a zoom and a Greek subtitle, to prove the graph parses."""
    ffmpeg = tool_exe("ffmpeg")
    ass = ROOT / "work" / "filter_check.ass"
    ass.write_text(
        """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 568
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,Noto Sans ExtraBold,40,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,1,5,20,20,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Word,,0,0,0,,{\\an5\\pos(160,380)}καλημέρα ά έ ί ώ ς
""",
        encoding="utf-8-sig",
    )
    events = [
        {
            "type": "zoom",
            "time": 0.1,
            "duration": 0.7,
            "params": {"mode": "in", "rest": 1.0, "target": 1.12, "attack": 0.2, "hold": 0.2, "release": 0.2},
        }
    ]
    zoom = zoom_expression(events, 1.0)
    graph = (
        f"color=c=0x202020:s=320x568:d=1:r=30,format=yuv420p,"
        f"scale=w='trunc(320*({zoom})/2)*2':h='trunc(568*({zoom})/2)*2':eval=frame,"
        f"crop=320:568:(in_w-320)/2:(in_h-568)/2,"
        f"subtitles='work/filter_check.ass':fontsdir='assets/fonts':charenc=UTF-8[vout]"
    )
    script = ROOT / "work" / "filter_check.txt"
    script.write_text(graph, encoding="utf-8")
    out = ROOT / "work" / "filter_check.mp4"
    result = run_cmd(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-filter_complex",
            graph,
            "-map",
            "[vout]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-t",
            "1",
            str(out),
        ]
    )
    require_ok(result, "δοκιμή φίλτρου zoom/υποτίτλων")
    print("Το φίλτρο zoom + ελληνικών υποτίτλων περνάει από το ffmpeg.")


if __name__ == "__main__":
    import sys

    if "--check-filters" in sys.argv:
        check_filters()
    else:
        render(preview="--preview" in sys.argv)
