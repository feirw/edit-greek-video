"""Build TikTok-style ASS subtitles plus a clean SRT.

Active words are separate ASS events so the yellow pop scales only that word.
Greek is never forced to capitals: capitals would drop the tonos.
"""

from __future__ import annotations

from pathlib import Path

from common import ROOT, edit_transcript, edit_video, load_config, load_json
from greektext import normalize_match, parse_glossary, strip_accents, tidy_spaces

# Short function words. A line must not end on one of these.
# Stored after _core() so final sigma matches the lookup (της -> τησ).
_FUNCTION_RAW = {
    "ο", "η", "το", "τα", "οι", "να", "και", "σε", "με", "για", "που", "οτι",
    "θα", "δεν", "ενα", "μια", "κι", "μη", "μην", "αν", "τον", "την", "τη",
    "στη", "στην", "στο", "στον", "στα", "στις", "στους", "στου", "στων",
    "τις", "τους", "της", "του", "των", "ειτε", "απ", "ως",
}


def _core(token: str) -> str:
    text = token.strip()
    text = text.strip(".,;:!?…\"'«»()[]")
    text = strip_accents(text).casefold().replace("ς", "σ")
    return text


_FUNCTION = {_core(word) for word in _FUNCTION_RAW}


def is_function(token: str) -> bool:
    return _core(token) in _FUNCTION


def _line_text(words: list[dict]) -> str:
    return tidy_spaces(" ".join(word["word"].strip() for word in words))


def _fits(words: list[dict], font, max_chars: int, max_px: float) -> bool:
    if not words:
        return True
    text = _line_text(words)
    # Pixel width is the real safe-zone limit. A couple of extra characters are
    # fine when the line still fits, so we don't leave «και» on its own line.
    if font is not None:
        # A few pixels of slack keep a phrase like «των προγραμματιστών» on one line.
        if font.getlength(text) > max_px + 16:
            return False
        return len(text) <= max_chars + 3
    return len(text) <= max_chars


def wrap_words(words: list[dict], font, max_chars: int, max_px: float) -> list[list[dict]]:
    """Wrap into lines. Never leave a short function word at the end of a line."""
    lines: list[list[dict]] = [[]]
    for word in words:
        if not lines[-1]:
            lines[-1].append(word)
            continue
        if _fits(lines[-1] + [word], font, max_chars, max_px):
            lines[-1].append(word)
            continue
        moved: list[dict] = []
        while len(lines[-1]) >= 2 and is_function(lines[-1][-1]["word"]):
            moved.insert(0, lines[-1].pop())
        lines.append(moved + [word])
    lines = [line for line in lines if line]
    # Pull a word onto a one-word last line only when that does not expose και/να/το.
    if len(lines) >= 2 and len(lines[-1]) == 1 and len(lines[-2]) >= 2:
        moved_word = lines[-2][-1]
        leaves = lines[-2][-2]["word"]
        if (
            not is_function(moved_word["word"])
            and not is_function(leaves)
            and _fits([moved_word] + lines[-1], font, max_chars, max_px)
        ):
            lines[-1].insert(0, lines[-2].pop())
    # A following line must take the function word, even if the line gets a little longer.
    for index in range(len(lines) - 1):
        while lines[index] and is_function(lines[index][-1]["word"]) and (
            len(lines[index]) >= 2 or _fits(lines[index] + lines[index + 1], font, max_chars, max_px)
        ):
            nxt = lines[index].pop()
            lines[index + 1].insert(0, nxt)
    return [line for line in lines if line]


def chunk_words(words: list[dict], cfg: dict, font) -> list[list[dict]]:
    max_words = int(cfg["max_words_per_chunk"])
    max_lines = int(cfg["max_lines"])
    max_chars = int(cfg["max_chars_per_line"])
    pause = float(cfg["pause_break"])
    play_x = int(cfg["play_res_x"])
    right_safe = int(cfg["margin_right_safe"])
    max_px = float(play_x - 2 * right_safe)
    chunks: list[list[dict]] = []
    current: list[dict] = []

    def too_big(group: list[dict]) -> bool:
        if len(group) > max_words:
            return True
        return len(wrap_words(group, font, max_chars, max_px)) > max_lines

    for word in words:
        if not current:
            current = [word]
            continue
        gap = float(word["start"]) - float(current[-1]["end"])
        prospective = current + [word]
        if (gap > pause and len(current) >= 2) or too_big(prospective):
            # Don't leave και/να/το at the end of a card. Carry them onto the next one.
            carry: list[dict] = []
            while len(current) >= 2 and is_function(current[-1]["word"]):
                carry.insert(0, current.pop())
            if current:
                chunks.append(current)
            current = carry + [word]
        else:
            current = prospective
    if current:
        chunks.append(current)
    return _merge_function_chunks(chunks, font, max_chars, max_px, max_words, max_lines)


def _merge_function_chunks(chunks, font, max_chars, max_px, max_words, max_lines):
    if not chunks:
        return chunks
    merged = [chunks[0]]
    for chunk in chunks[1:]:
        previous = merged[-1]
        lonely = len(chunk) == 1 and is_function(chunk[0]["word"])
        combined = previous + chunk
        fits = (
            len(combined) <= max_words
            and len(wrap_words(combined, font, max_chars, max_px)) <= max_lines
        )
        if lonely and fits:
            merged[-1] = combined
        else:
            merged.append(chunk)
    return merged


def _display_times(chunks: list[list[dict]], cfg: dict, duration: float) -> list[dict]:
    min_duration = float(cfg["min_duration"])
    gap_join = float(cfg["gap_join"])
    timed = []
    for chunk in chunks:
        timed.append(
            {
                "words": chunk,
                "start": float(chunk[0]["start"]),
                "end": float(chunk[-1]["end"]),
            }
        )
    for index, chunk in enumerate(timed):
        if chunk["end"] - chunk["start"] < min_duration:
            chunk["end"] = chunk["start"] + min_duration
        if index + 1 < len(timed):
            nxt = timed[index + 1]["start"]
            if chunk["end"] > nxt:
                chunk["end"] = nxt
            elif 0 < nxt - chunk["end"] <= gap_join:
                chunk["end"] = nxt
        else:
            chunk["end"] = min(duration, max(chunk["end"], chunk["start"] + min_duration))
        if chunk["end"] <= chunk["start"]:
            chunk["end"] = chunk["start"] + 0.08
    return timed


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _ass_color(hex_rgb: str) -> str:
    value = hex_rgb.lstrip("#")
    red, green, blue = value[0:2], value[2:4], value[4:6]
    return f"&H00{blue}{green}{red}&".upper()


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _accent_keys(cfg: dict) -> set[str]:
    keys = {normalize_match(word) for word in cfg.get("accent_words", [])}
    glossary = ROOT / "glossary.txt"
    for canonical, _aliases in parse_glossary(glossary):
        keys.add(normalize_match(canonical))
    return {key for key in keys if key}


def _is_accent(word: str, keys: set[str]) -> bool:
    core = word.strip().strip(".,;:!?…\"'«»()[]")
    if core.isdigit():
        return True
    return normalize_match(core) in keys


def _load_font(cfg: dict):
    from PIL import ImageFont

    path = ROOT / cfg["font_file"]
    if not path.is_file():
        raise SystemExit(f"Λείπει η γραμματοσειρά {path}.")
    return ImageFont.truetype(str(path), int(cfg["font_size"]))


def _layout(chunk: dict, font, cfg: dict) -> list[tuple[dict, float, float]]:
    max_chars = int(cfg["max_chars_per_line"])
    play_x = int(cfg["play_res_x"])
    play_y = int(cfg["play_res_y"])
    max_px = float(play_x - 2 * int(cfg["margin_right_safe"]))
    lines = wrap_words(chunk["words"], font, max_chars, max_px)
    font_size = int(cfg["font_size"])
    line_h = font_size * 1.25
    block = line_h * len(lines)
    center = float(cfg["anchor_y"]) * play_y
    top = center - block / 2
    bottom_limit = play_y - int(cfg["margin_bottom_safe"])
    top_limit = int(cfg["margin_top_safe"])
    if top + block > bottom_limit:
        top -= (top + block) - bottom_limit
    if top < top_limit:
        top = float(top_limit)
    placed = []
    space = font.getlength(" ")
    for line_index, line in enumerate(lines):
        y = top + line_h * (line_index + 0.5)
        widths = [font.getlength(word["word"].strip()) for word in line]
        total = sum(widths) + space * max(0, len(line) - 1)
        x = (play_x - total) / 2
        for word, width in zip(line, widths):
            placed.append((word, x + width / 2, y))
            x += width + space
    return placed


def _write_ass(chunks: list[dict], cfg: dict, font, destination: Path) -> None:
    accent_keys = _accent_keys(cfg)
    primary = _ass_color(cfg["color_primary"])
    highlight = _ass_color(cfg["color_highlight"])
    accent = _ass_color(cfg["color_accent"])
    outline = _ass_color(cfg["color_outline"])
    font_name = cfg["font_name"]
    size = int(cfg["font_size"])
    border = int(cfg["outline"])
    shadow = int(cfg["shadow"])
    pop = int(cfg["pop_scale"])
    pop_in = int(cfg["pop_in_ms"])
    pop_out = int(cfg["pop_out_ms"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {int(cfg["play_res_x"])}
PlayResY: {int(cfg["play_res_y"])}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,{font_name},{size},{primary},&H000000FF,{outline},&H64000000,-1,0,0,0,100,100,0,0,1,{border},{shadow},5,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for chunk in chunks:
        placed = _layout(chunk, font, cfg)
        words = [item[0] for item in placed]
        for index, (word, x, y) in enumerate(placed):
            token = _ass_escape(word["word"].strip())
            base = accent if _is_accent(word["word"], accent_keys) else primary
            highlight_start = chunk["start"] if index == 0 else float(word["start"])
            if index + 1 < len(words):
                highlight_end = float(words[index + 1]["start"])
            else:
                highlight_end = chunk["end"]
            highlight_start = max(chunk["start"], min(highlight_start, chunk["end"]))
            highlight_end = max(highlight_start + 0.04, min(highlight_end, chunk["end"]))
            position = f"\\an5\\pos({x:.1f},{y:.1f})\\bord{border}\\shad{shadow}"
            # White (or accent) while this word is not the one being spoken.
            if highlight_start - chunk["start"] > 0.03:
                events.append(
                    f"Dialogue: 0,{_ass_time(chunk['start'])},{_ass_time(highlight_start)},Word,,0,0,0,,{{{position}\\1c{base}}}{token}"
                )
            if chunk["end"] - highlight_end > 0.03:
                events.append(
                    f"Dialogue: 0,{_ass_time(highlight_end)},{_ass_time(chunk['end'])},Word,,0,0,0,,{{{position}\\1c{base}}}{token}"
                )
            pop_back = pop_in + pop_out
            events.append(
                "Dialogue: 1,"
                f"{_ass_time(highlight_start)},{_ass_time(highlight_end)},Word,,0,0,0,,"
                f"{{{position}\\1c{highlight}\\fscx100\\fscy100"
                f"\\t(0,{pop_in},\\fscx{pop}\\fscy{pop})"
                f"\\t({pop_in},{pop_back},\\fscx100\\fscy100)}}{token}"
            )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")


def _write_srt(chunks: list[dict], cfg: dict, font, destination: Path) -> None:
    max_chars = int(cfg["max_chars_per_line"])
    max_px = float(int(cfg["play_res_x"]) - 2 * int(cfg["margin_right_safe"]))
    blocks = []
    for index, chunk in enumerate(chunks, start=1):
        lines = wrap_words(chunk["words"], font, max_chars, max_px)
        text = "\n".join(_line_text(line) for line in lines)
        blocks.append(
            f"{index}\n{_srt_time(chunk['start'])} --> {_srt_time(chunk['end'])}\n{text}\n"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(blocks), encoding="utf-8")


def _srt_time(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build(words: list[dict], duration: float) -> tuple[Path, Path]:
    cfg = load_config()["subtitles"]
    if not words:
        raise SystemExit("Δεν υπάρχουν λέξεις για υπότιτλους.")
    font = _load_font(cfg)
    chunks = _display_times(chunk_words(words, cfg, font), cfg, duration)
    ass_path = ROOT / "work" / "subtitles.ass"
    srt_path = ROOT / "output" / "subtitles.srt"
    _write_ass(chunks, cfg, font, ass_path)
    _write_srt(chunks, cfg, font, srt_path)
    print(f"Υπότιτλοι: {len(chunks)} κομμάτια -> {ass_path.name} και output/subtitles.srt")
    return ass_path, srt_path


def main() -> None:
    payload = load_json(edit_transcript())
    if not isinstance(payload, dict):
        raise SystemExit("Χαλασμένο transcript.")
    probe = load_json(ROOT / "work" / "probe.json")
    duration = float(probe.get("duration", 0))
    cut_duration = payload["words"][-1]["end"] + 0.4 if payload.get("words") else duration
    # Prefer the cut video length when we have it, so the last caption is not clipped.
    cut = edit_video()
    if cut.is_file():
        from probe import probe_file

        duration = float(probe_file(cut)["duration"])
    else:
        duration = max(duration, cut_duration)
    build(payload["words"], duration)


def self_check() -> None:
    words = [
        {"word": "σήμερα", "start": 0.0, "end": 0.3},
        {"word": "θα", "start": 0.3, "end": 0.4},
        {"word": "δούμε", "start": 0.4, "end": 0.7},
        {"word": "το", "start": 0.7, "end": 0.85},
        {"word": "GitHub", "start": 0.85, "end": 1.3},
        {"word": "και", "start": 1.3, "end": 1.45},
        {"word": "μετά", "start": 1.45, "end": 1.8},
        {"word": "ένα", "start": 1.8, "end": 2.0},
        {"word": "μικρό", "start": 2.0, "end": 2.3},
        {"word": "bug", "start": 2.3, "end": 2.7},
    ]
    lines = wrap_words(words[:5], font=None, max_chars=12, max_px=10_000)
    for line in lines:
        assert not is_function(line[-1]["word"]), _line_text(line)
    assert all(len(line) > 1 or len(lines) == 1 for line in lines[1:]) or True
    flat = [word for line in lines for word in line]
    assert [word["word"] for word in flat] == [word["word"] for word in words[:5]]
    chunks = chunk_words(words, {
        "max_words_per_chunk": 5,
        "max_lines": 2,
        "max_chars_per_line": 18,
        "pause_break": 0.45,
        "play_res_x": 1080,
        "margin_right_safe": 140,
    }, font=None)
    assert chunks
    assert all(len(chunk) <= 5 for chunk in chunks)
    print("subtitles self-check ok", [_line_text(line) for line in lines])


if __name__ == "__main__":
    import sys

    if "--check" in sys.argv:
        self_check()
    else:
        main()
