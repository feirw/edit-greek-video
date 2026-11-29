"""Greek orthography cleanup, glossary enforcement, and review realignment.

The spoken words stay in order. This module only fixes spelling, script, and
number formatting. Uncertain tokens are flagged for the review file.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path

# Latin letters that Whisper sometimes drops inside an otherwise Greek word.
_LOOKALIKE = str.maketrans(
    {
        "o": "ο",
        "O": "Ο",
        "a": "α",
        "A": "Α",
        "e": "ε",
        "E": "Ε",
        "v": "ν",
        "V": "Ν",
        "p": "ρ",
        "P": "Ρ",
    }
)

_ACCENTED = set("άέήίόύώΐΰΆΈΉΊΌΎΏ")
_VOWEL_BASE = set("αεηιουω")

# Standalone amounts. ένα/μια stay words unless they follow a ten (είκοσι ένα -> 21).
_NUMBER_WORDS = {
    "μηδεν": "0",
    "δυο": "2",
    "τρια": "3",
    "τρεις": "3",
    "τεσσερα": "4",
    "τεσσερις": "4",
    "πεντε": "5",
    "εξι": "6",
    "εφτα": "7",
    "επτα": "7",
    "οκτω": "8",
    "οχτω": "8",
    "εννια": "9",
    "εννεα": "9",
    "δεκα": "10",
    "εντεκα": "11",
    "δωδεκα": "12",
    "δεκατρια": "13",
    "δεκατεσσερα": "14",
    "δεκαπεντε": "15",
    "δεκαεξι": "16",
    "δεκαεφτα": "17",
    "δεκαεπτα": "17",
    "δεκαοκτω": "18",
    "δεκαεννια": "19",
    "εικοσι": "20",
    "τριαντα": "30",
    "σαραντα": "40",
    "πενηντα": "50",
    "εξηντα": "60",
    "εβδομηντα": "70",
    "ογδοντα": "80",
    "ενενηντα": "90",
    "εκατο": "100",
}

_TENS = {"20", "30", "40", "50", "60", "70", "80", "90"}
_ONE_AFTER_TEN = {"ενα", "μια", "ενας", "μιαν"}

_PUNCT_RE = re.compile(r"^([^\w]*)(.*?)([^\w]*)$", re.UNICODE)


def has_greek(text: str) -> bool:
    return any("\u0370" <= ch <= "\u03ff" or "\u1f00" <= ch <= "\u1fff" for ch in text)


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def normalize_match(text: str) -> str:
    """Accent-insensitive key used only for glossary matching."""
    if has_greek(text):
        text = text.translate(_LOOKALIKE)
    text = strip_accents(text).casefold()
    text = text.replace("ς", "σ")
    text = re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def _split_punct(token: str) -> tuple[str, str, str]:
    match = _PUNCT_RE.match(token.strip())
    if not match:
        return "", token.strip(), ""
    return match.group(1), match.group(2), match.group(3)


def _fix_sigma(core: str) -> str:
    if not has_greek(core) or not core:
        return core
    chars = list(core)
    for index in range(len(chars) - 1):
        if chars[index] == "ς":
            chars[index] = "σ"
    if chars[-1] == "σ":
        chars[-1] = "ς"
    return "".join(chars)


def _syllable_count(core: str) -> int:
    base = strip_accents(core).casefold().replace("ς", "σ")
    count = 0
    previous_vowel = False
    for ch in base:
        is_vowel = ch in _VOWEL_BASE
        if is_vowel and not previous_vowel:
            count += 1
        previous_vowel = is_vowel
    return count


def _has_accent(core: str) -> bool:
    return any(ch in _ACCENTED for ch in core)


def fix_token(token: str) -> tuple[str, bool]:
    """Return (cleaned token, needs_accent_review).

    Polysyllabic Greek words with no tonos are flagged, not guessed.
    """
    leading, core, trailing = _split_punct(token)
    if not core:
        return token.strip(), False
    shouted = False
    letters = [ch for ch in core if ch.isalpha()]
    if len(letters) >= 2 and has_greek(core) and all(ch.isupper() for ch in letters):
        core = core.lower()
        shouted = True
    if has_greek(core):
        core = core.translate(_LOOKALIKE)
        core = _fix_sigma(core)
    core = unicodedata.normalize("NFC", core)
    uncertain_accent = shouted or (
        has_greek(core) and _syllable_count(core) >= 2 and not _has_accent(core)
    )
    return f"{leading}{core}{trailing}", uncertain_accent


def parse_glossary(path: Path) -> list[tuple[str, list[list[str]]]]:
    entries: list[tuple[str, list[list[str]]]] = []
    if not path.is_file():
        return entries
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        canonical, _, rest = line.partition("|")
        canonical = canonical.strip()
        aliases: list[list[str]] = []
        for piece in rest.split(","):
            key = normalize_match(piece)
            if not key or sum(len(part) for part in key.split()) < 3:
                continue
            aliases.append(key.split())
        if canonical and aliases:
            entries.append((canonical, aliases))
    return entries


def apply_glossary(words: list[dict], glossary_path: Path) -> list[dict]:
    """Replace transliterations with the canonical spelling, longest alias first."""
    ranked: list[tuple[int, list[str], str]] = []
    for canonical, aliases in parse_glossary(glossary_path):
        for alias in aliases:
            ranked.append((len(alias), alias, canonical))
    ranked.sort(key=lambda item: (-item[0], -sum(len(part) for part in item[1])))
    if not ranked:
        return words

    keys = [normalize_match(word["word"]) for word in words]
    output: list[dict] = []
    index = 0
    while index < len(words):
        matched = False
        for length, alias, canonical in ranked:
            if keys[index : index + length] != alias:
                continue
            group = words[index : index + length]
            probability = min(float(item.get("probability", 1.0)) for item in group)
            output.append(
                {
                    "word": canonical,
                    "start": group[0]["start"],
                    "end": group[-1]["end"],
                    "probability": probability,
                    "uncertain": False,
                }
            )
            index += length
            matched = True
            break
        if not matched:
            output.append(words[index])
            index += 1
    return output


def numbers_as_digits(words: list[dict], enabled: bool = True) -> list[dict]:
    """Write number words as digits. ένα/μια stay words except after a ten."""
    if not enabled:
        return words
    output: list[dict] = []
    for word in words:
        leading, core, trailing = _split_punct(word["word"])
        key = normalize_match(core)
        replacement = _NUMBER_WORDS.get(key)
        if replacement is None and key in _ONE_AFTER_TEN and output:
            previous_core = _split_punct(output[-1]["word"])[1]
            if previous_core in _TENS:
                # είκοσι ένα -> 21, and drop the separate «ένα».
                tens = int(previous_core)
                output[-1] = dict(output[-1])
                output[-1]["word"] = f"{tens + 1}{trailing}"
                output[-1]["end"] = word["end"]
                continue
        if replacement is None:
            output.append(word)
            continue
        updated = dict(word)
        updated["word"] = f"{leading}{replacement}{trailing}"
        output.append(updated)
    return _collapse_digit_tokens(output)


def _collapse_digit_tokens(words: list[dict]) -> list[dict]:
    """Join a run of single spoken digits (2 0 2 6 -> 2026)."""
    output: list[dict] = []
    index = 0
    while index < len(words):
        core = _split_punct(words[index]["word"])[1]
        if len(core) == 1 and core.isdigit():
            end = index + 1
            while end < len(words):
                nxt = _split_punct(words[end]["word"])[1]
                if len(nxt) == 1 and nxt.isdigit():
                    end += 1
                else:
                    break
            if end - index >= 2:
                digits = "".join(_split_punct(words[pos]["word"])[1] for pos in range(index, end))
                trailing = _split_punct(words[end - 1]["word"])[2]
                output.append(
                    {
                        "word": f"{digits}{trailing}",
                        "start": words[index]["start"],
                        "end": words[end - 1]["end"],
                        "probability": min(float(words[pos].get("probability", 1.0)) for pos in range(index, end)),
                        "uncertain": False,
                    }
                )
                index = end
                continue
        output.append(words[index])
        index += 1
    return output


def tidy_spaces(text: str) -> str:
    text = re.sub(r"\s+([,.;:!?…])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def postprocess_words(
    words: list[dict],
    glossary_path: Path,
    *,
    uncertain_probability: float = 0.55,
    numbers: bool = True,
) -> list[dict]:
    cleaned: list[dict] = []
    for word in words:
        token = str(word.get("word", "")).strip()
        if not token:
            continue
        fixed, accent_flag = fix_token(token)
        probability = float(word.get("probability", 1.0))
        cleaned.append(
            {
                "word": fixed,
                "start": round(float(word["start"]), 3),
                "end": round(float(word["end"]), 3),
                "probability": probability,
                "uncertain": bool(accent_flag or probability < uncertain_probability),
            }
        )
    cleaned = _monotonic(cleaned)
    cleaned = apply_glossary(cleaned, glossary_path)
    cleaned = numbers_as_digits(cleaned, enabled=numbers)
    return _monotonic(cleaned)


def _monotonic(words: list[dict]) -> list[dict]:
    previous_end = 0.0
    output: list[dict] = []
    for word in words:
        item = dict(word)
        start = max(float(item["start"]), previous_end)
        end = max(float(item["end"]), start + 0.04)
        item["start"] = round(start, 3)
        item["end"] = round(end, 3)
        previous_end = item["end"]
        output.append(item)
    return output


def words_to_text(words: list[dict], *, mark_uncertain: bool = False) -> str:
    parts: list[str] = []
    for word in words:
        token = str(word["word"]).strip()
        if mark_uncertain and word.get("uncertain") and not token.endswith("[?]"):
            token = f"{token} [?]"
        parts.append(token)
    return tidy_spaces(" ".join(parts))


def format_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(int(minutes), 60)
    if hours:
        return f"{hours:02d}:{int(minutes):02d}:{secs:05.2f}"
    return f"{int(minutes):02d}:{secs:05.2f}"


def review_text(words: list[dict]) -> str:
    """Readable transcript. Timestamp lines are hints; the body text is what gets re-aligned."""
    header = (
        "# Διόρθωσε μόνο το κείμενο. Μην αλλάξεις τη σειρά των προτάσεων.\n"
        "# Οι γραμμές [χρόνος] είναι για σένα. Σβήσε το [?] μόλις διορθώσεις τη λέξη.\n"
        "# Άφησε τους αγγλικούς τεχνικούς όρους με λατινικούς χαρακτήρες.\n"
    )
    if not words:
        return header + "\n(κενή απομαγνητοφώνηση)\n"
    blocks: list[list[dict]] = []
    current: list[dict] = []
    for word in words:
        if current and (
            word["start"] - current[-1]["end"] > 0.7 or len(current) >= 14
        ):
            blocks.append(current)
            current = []
        current.append(word)
    if current:
        blocks.append(current)
    lines = [header]
    for block in blocks:
        start = format_timestamp(block[0]["start"])
        end = format_timestamp(block[-1]["end"])
        lines.append(f"[{start} – {end}]")
        lines.append(words_to_text(block, mark_uncertain=True))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_review(text: str) -> list[str]:
    """Pull corrected tokens out of a review file, ignoring comments and time headings."""
    body: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if re.match(r"^\[[0-9]", line):
            continue
        line = re.sub(r"\s*\[\?\]", "", line)
        body.append(line)
    joined = tidy_spaces(" ".join(body))
    if not joined:
        return []
    return joined.split(" ")


def _split_span(start: float, end: float, tokens: list[str]) -> list[dict]:
    weights = [max(1, len(normalize_match(token))) for token in tokens]
    total = sum(weights) or 1
    duration = max(end - start, 0.05 * len(tokens))
    cursor = start
    output: list[dict] = []
    for token, weight in zip(tokens, weights):
        piece = duration * weight / total
        output.append(
            {
                "word": token,
                "start": round(cursor, 3),
                "end": round(cursor + piece, 3),
                "probability": 1.0,
                "uncertain": False,
            }
        )
        cursor += piece
    return output


def realign(old_words: list[dict], new_tokens: list[str]) -> list[dict]:
    """Keep original timings and spread time when a correction splits or merges words."""
    if not new_tokens:
        return []
    if not old_words:
        return _split_span(0.0, 0.08 * len(new_tokens), new_tokens)
    old_keys = [normalize_match(word["word"]) for word in old_words]
    new_keys = [normalize_match(token) for token in new_tokens]
    matcher = difflib.SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
    result: list[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset, index in enumerate(range(i1, i2)):
                item = dict(old_words[index])
                item["word"] = new_tokens[j1 + offset]
                item["uncertain"] = False
                result.append(item)
        elif tag == "replace":
            result.extend(
                _split_span(old_words[i1]["start"], old_words[i2 - 1]["end"], new_tokens[j1:j2])
            )
        elif tag == "insert":
            tokens = new_tokens[j1:j2]
            if result:
                previous = result[-1]
                room = previous["end"] - previous["start"]
                borrowed = min(room * 0.4, 0.12 * len(tokens))
                borrowed = max(borrowed, min(room * 0.5, 0.06 * len(tokens)))
                if room - borrowed >= 0.05:
                    cut = previous["end"] - borrowed
                    previous["end"] = round(cut, 3)
                    result.extend(_split_span(cut, cut + borrowed, tokens))
                else:
                    start = previous["end"]
                    result.extend(_split_span(start, start + 0.08 * len(tokens), tokens))
            else:
                anchor = old_words[0]["start"]
                result.extend(_split_span(max(0.0, anchor - 0.08 * len(tokens)), anchor, tokens))
        # Deletions simply drop the old word. Neighbors keep their own timestamps.
    return _monotonic(result)


def self_check() -> None:
    fixed, _flag = fix_token("καλοσ")
    assert fixed == "καλος", fixed
    fixed, _flag = fix_token("ςπίτι")
    assert fixed == "σπίτι", fixed
    fixed, flag = fix_token("πpoγραμμα")
    assert fixed == "προγραμμα", fixed
    assert flag is True
    fixed, flag = fix_token("καλημέρα")
    assert fixed == "καλημέρα", fixed
    assert flag is False
    fixed, _flag = fix_token("Python")
    assert fixed == "Python", fixed

    words = [
        {"word": "γκιτ", "start": 0.0, "end": 0.2, "probability": 0.9},
        {"word": "χαμπ", "start": 0.2, "end": 0.5, "probability": 0.9},
        {"word": "είναι", "start": 0.5, "end": 0.8, "probability": 0.95},
        {"word": "πάιθον", "start": 0.8, "end": 1.2, "probability": 0.4},
    ]
    glossary = Path(__file__).resolve().parent.parent / "glossary.txt"
    processed = postprocess_words(words, glossary, uncertain_probability=0.55)
    assert processed[0]["word"] == "GitHub", processed
    assert abs(processed[0]["end"] - 0.5) < 0.02
    assert any(item["word"] == "Python" for item in processed), processed

    realigned = realign(processed, ["GitHub", "είναι", "ωραίο", "Python"])
    assert [item["word"] for item in realigned] == ["GitHub", "είναι", "ωραίο", "Python"]
    assert realigned[0]["start"] == processed[0]["start"]
    digits = numbers_as_digits(
        [
            {"word": "είκοσι", "start": 0, "end": 0.2, "probability": 1},
            {"word": "πέντε", "start": 0.2, "end": 0.4, "probability": 1},
        ]
    )
    assert digits[0]["word"] == "20", digits
    assert digits[1]["word"] == "5", digits
    combined = numbers_as_digits(
        [
            {"word": "είκοσι", "start": 0, "end": 0.2, "probability": 1},
            {"word": "ένα", "start": 0.2, "end": 0.4, "probability": 1},
        ]
    )
    assert len(combined) == 1 and combined[0]["word"] == "21", combined


if __name__ == "__main__":
    self_check()
    print("greektext self-check ok")
