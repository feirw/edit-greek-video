"""Turn the transcript into a sparse, editable list of visual and audio events.

Nothing is burned in until render.py reads work/edit_plan.json, so vetoes are
just edits to that file.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

from common import ROOT, edit_transcript, edit_video, load_config, load_json, save_json
from greektext import normalize_match, parse_glossary

# Spoken forms are matched after accent stripping. Values are Noto emoji codepoints.
_EMOJI = {
    "bug": "1f41b",
    "λαθος": "274c",
    "error": "274c",
    "προβλημα": "26a0",
    "προσοχη": "26a0",
    "τελειο": "1f525",
    "τελεια": "1f525",
    "απιστευτο": "1f92f",
    "απιστευτη": "1f92f",
    "ιδεα": "1f4a1",
    "μυστικο": "1f92b",
    "δωρεαν": "1f4b0",
    "χρηματα": "1f4b0",
    "γρηγορα": "26a1",
    "ευκολα": "1f44d",
    "κωδικας": "1f4bb",
    "κωδικα": "1f4bb",
    "python": "1f40d",
    "github": "1f4bb",
    "api": "1f50c",
    "chatgpt": "1f916",
    "cursor": "2728",
    "tiktok": "1f3b5",
    "deploy": "1f680",
    "frontend": "1f3a8",
    "backend": "1f4bb",
    "linux": "1f427",
    "windows": "1fa9f",
    "ai": "1f916",
    "software": "1f4bb",
    "engineer": "1f4bb",
    "design": "1f3a8",
    "startup": "1f680",
    "hr": "1f465",
    "security": "1f512",
    "learning": "1f9e0",
    "σοβαρα": "1f62e",
    "σταματα": "1f6d1",
}

_ERROR = {"bug", "λαθος", "error", "προβλημα", "αποτυχια"}
_POSITIVE = {"τελεια", "τελειο", "σωστα", "σωστο", "ετοιμο", "ετοιμη", "ωραια", "ωραιο", "ευκολα", "ναι", "απιστευτο"}
_CODE = {
    "python", "κωδικα", "κωδικας", "code", "terminal", "git", "github", "api",
    "html", "css", "javascript", "function", "συναρτηση", "debug", "deploy",
    "frontend", "backend", "cursor", "chatgpt",
}
_COMEDY = {"σοβαρα", "σταματα", "οχι", "τι"}
_REVEAL = {"κοιτα", "ιδου", "αυτο", "κολπο", "λοιπον"}


def _key(token: str) -> str:
    return normalize_match(token.strip(".,;:!?…\"'«»()[]"))


def _user_image(token: str) -> Path | None:
    folder = ROOT / "assets" / "images"
    key = _key(token)
    if not key or not folder.is_dir():
        return None
    for path in folder.iterdir():
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        if _key(path.stem) == key:
            return path
    return None


def _download_emoji(codepoint: str) -> Path | None:
    destination = ROOT / "assets" / "images" / f"emoji_{codepoint}.png"
    if destination.is_file() and destination.stat().st_size > 500:
        return destination
    urls = [
        f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/{codepoint}.png",
        f"https://cdn.jsdelivr.net/gh/twitter/twemoji@14.0.2/assets/72x72/{codepoint}.png",
    ]
    for url in urls:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "edit-greek-video"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
            if len(data) > 500:
                destination.write_bytes(data)
                return destination
        except Exception:
            continue
    return None


def _asset_for(token: str, overlays_on: bool, allow_emoji: bool = True) -> str | None:
    if not overlays_on:
        return None
    user = _user_image(token)
    if user is not None:
        return str(user.relative_to(ROOT)).replace("\\", "/")
    if not allow_emoji:
        return None
    codepoint = _EMOJI.get(_key(token))
    if not codepoint:
        return None
    path = _download_emoji(codepoint)
    if path is None:
        return None
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _face_box(cuts: dict, src_w: int, src_h: int, dst_w: int, dst_h: int):
    face = cuts.get("face")
    if not face:
        return None
    scale = max(dst_w / src_w, dst_h / src_h)
    off_x = (src_w * scale - dst_w) / 2
    off_y = (src_h * scale - dst_h) / 2
    return {
        "x": face["x"] * src_w * scale - off_x,
        "y": face["y"] * src_h * scale - off_y,
        "w": face["w"] * src_w * scale,
        "h": face["h"] * src_h * scale,
    }


def _overlaps(a, b, pad: float = 12) -> bool:
    return not (
        a[0] + a[2] + pad < b[0]
        or b[0] + b[2] + pad < a[0]
        or a[1] + a[3] + pad < b[1]
        or b[1] + b[3] + pad < a[1]
    )


def _place(index: int, face, cfg: dict) -> tuple[int, int]:
    subs = cfg["subtitles"]
    size = int(cfg["overlays"]["size"])
    width = int(cfg["export"]["width"])
    height = int(cfg["export"]["height"])
    top = int(subs["margin_top_safe"])
    right = int(subs["margin_right_safe"])
    bottom = int(subs["margin_bottom_safe"])
    sub_top = height * float(subs["anchor_y"]) - 160
    blockers = [
        (0, 0, width, top),
        (width - right, 0, right, height),
        (0, height - bottom, width, bottom),
        (40, sub_top, width - 80, height - bottom - sub_top),
    ]
    if face:
        blockers.append((face["x"], face["y"], face["w"], face["h"]))
    candidates = [
        (64, top + 30),
        (64, top + 280),
        (64, top + 520),
        (64, int(sub_top - size - 30)),
        (width - right - size - 40, top + 300),
    ]
    for x, y in candidates:
        box = (x, y, size, size)
        if y < top or y + size > height - bottom:
            continue
        if all(not _overlaps(box, blocker) for blocker in blockers):
            return int(x), int(y)
    return 64, min(candidates, key=lambda item: index % 3)[1] if False else int(min(top + 40 + (index % 3) * 220, sub_top - size - 20))


def _candidates(words: list[dict], glossary_keys: set[str]) -> list[dict]:
    found: list[dict] = []
    previous_end = -1.0
    for index, word in enumerate(words):
        token = word["word"]
        key = _key(token)
        gap = float(word["start"]) - previous_end if previous_end >= 0 else 99
        sentence = index == 0 or gap > 0.55 or words[index - 1]["word"].rstrip().endswith((".", "!", "?", "…"))
        kind = None
        priority = 40
        if key in _ERROR:
            kind, priority = "error", 90
        elif key in glossary_keys or key in _CODE or key.isdigit():
            kind, priority = "keyword", 80
        elif key in _COMEDY:
            kind, priority = "comedy", 75
        elif key in _POSITIVE:
            kind, priority = "positive", 65
        elif key in _REVEAL:
            kind, priority = "reveal", 70
        elif sentence:
            kind, priority = "sentence", 50
        previous_end = float(word["end"])
        if kind is None:
            continue
        found.append(
            {
                "time": round(float(word["start"]), 3),
                "word": token.strip(),
                "key": key,
                "kind": kind,
                "priority": priority,
            }
        )
    return found


def _select(candidates: list[dict], gap: float) -> list[dict]:
    chosen: list[dict] = []
    for candidate in sorted(candidates, key=lambda item: (-item["priority"], item["time"])):
        if any(abs(candidate["time"] - other["time"]) < gap for other in chosen):
            continue
        chosen.append(candidate)
    chosen.sort(key=lambda item: item["time"])
    if not chosen or chosen[0]["time"] > 1.0:
        chosen.insert(0, {"time": 0.12, "word": "", "key": "", "kind": "hook", "priority": 100})
    else:
        chosen[0]["kind"] = chosen[0]["kind"] if chosen[0]["kind"] != "sentence" else "hook"
        if chosen[0]["time"] <= 1.0 and chosen[0]["priority"] <= 50:
            chosen[0]["kind"] = "hook"
    return chosen


def _sfx_for(beat: dict, vibe: str, comedy_left: list[int]) -> tuple[str, str]:
    kind = beat["kind"]
    if kind == "error":
        return "error", "Ήχος λάθους στη λέξη"
    if kind == "comedy" and vibe == "fun" and comedy_left[0] > 0:
        asset = "scratch" if comedy_left[0] >= 2 else "boom"
        comedy_left[0] -= 1
        return asset, "Σύντομος κωμικός ήχος, μία από τις λίγες φορές"
    if kind in {"keyword", "reveal"} and beat["key"] in _CODE:
        return "typing", "Ήχος πληκτρολογίου σε αναφορά κώδικα"
    if kind == "positive":
        return "ding", "Μικρό ding σε θετικό σημείο"
    return "whoosh", "Whoosh στο zoom"


def _extra_sfx(words: list[dict], extras: list[dict]) -> list[dict]:
    keys = [normalize_match(word["word"]) for word in words]
    events = []
    for extra in extras:
        target = [normalize_match(t) for t in str(extra["phrase"]).split() if normalize_match(t)]
        anchor = normalize_match(str(extra.get("word") or extra["phrase"].split()[0]))
        asset = ROOT / extra["asset"]
        if not asset.is_file():
            print(f"Λείπει το {extra['asset']}. Το παραλείπω.")
            continue
        for i in range(len(keys) - len(target) + 1):
            if keys[i:i + len(target)] == target:
                offset = target.index(anchor) if anchor in target else 0
                events.append(
                    {
                        "time": round(float(words[i + offset]["start"]), 3),
                        "duration": 0.5,
                        "type": "sfx",
                        "asset": str(extra["asset"]).replace("\\", "/"),
                        "params": {"name": Path(extra["asset"]).stem, "volume_db": float(extra.get("volume_db", -15))},
                        "reason": extra.get("reason", f"Ηχητικό στο «{extra['phrase']}»"),
                        "pinned": True,
                    }
                )
                break
        else:
            print(f"Δεν βρήκα τη φράση «{extra['phrase']}» για ηχητικό.")
    return events


def _extra_overlays(words: list[dict], extras: list[dict], cfg: dict, face) -> list[dict]:
    """Phrase-anchored image overlays (screenshots/cards), not emoji."""
    keys = [normalize_match(word["word"]) for word in words]
    events = []
    size = int(cfg["overlays"].get("size", 280))
    duration = float(cfg["overlays"].get("duration", 1.6))
    pop = float(cfg["overlays"].get("pop", 0.30))
    for index, extra in enumerate(extras):
        target = [normalize_match(t) for t in str(extra["phrase"]).split() if normalize_match(t)]
        anchor = normalize_match(str(extra.get("word") or extra["phrase"].split()[0]))
        asset = ROOT / extra["asset"]
        if not asset.is_file():
            print(f"Λείπει η εικόνα {extra['asset']}. Την παραλείπω.")
            continue
        for i in range(len(keys) - len(target) + 1):
            if keys[i:i + len(target)] == target:
                offset = target.index(anchor) if anchor in target else 0
                x, y = _place(index, face, cfg)
                if "x" in extra:
                    x = int(extra["x"])
                if "y" in extra:
                    y = int(extra["y"])
                params = {
                    "x": x,
                    "y": y,
                    "size": int(extra.get("size", size)),
                    "pop": float(extra.get("pop", pop)),
                }
                if extra.get("fit"):
                    params["fit"] = str(extra["fit"])
                if "height" in extra:
                    params["height"] = int(extra["height"])
                events.append(
                    {
                        "time": round(float(words[i + offset]["start"]), 3),
                        "duration": float(extra.get("duration", duration)),
                        "type": "overlay",
                        "asset": str(extra["asset"]).replace("\\", "/"),
                        "params": params,
                        "reason": extra.get("reason", f"Εικόνα στο «{extra['phrase']}»"),
                        "pinned": True,
                    }
                )
                break
        else:
            print(f"Δεν βρήκα τη φράση «{extra['phrase']}» για εικόνα.")
    return events


def build_plan() -> dict:
    cfg = load_config()
    payload = load_json(edit_transcript())
    cuts = load_json(ROOT / "work" / "cuts.json") if (ROOT / "work" / "cuts.json").is_file() else {}
    words = payload["words"]
    density = cfg.get("effects_density", "medium")
    gap = float(cfg["density_gap"][density])
    glossary_keys = {normalize_match(canonical) for canonical, _aliases in parse_glossary(ROOT / "glossary.txt")}
    beats = _select(_candidates(words, glossary_keys), gap)
    zoom_cfg = cfg["zoom"]
    vibe = str(cfg.get("vibe", "fun"))
    comedy_left = [int(cfg["sfx"]["max_comedy"]) if vibe == "fun" else 0]
    face = None
    from probe import probe_file

    cut_info = probe_file(edit_video())
    face = _face_box(
        cuts if isinstance(cuts, dict) else {},
        int(cut_info["display_width"]),
        int(cut_info["display_height"]),
        int(cfg["export"]["width"]),
        int(cfg["export"]["height"]),
    )
    events: list[dict] = []
    last_overlay = -999.0
    overlay_index = 0
    zoom_mode = "in"
    reveal_used = False
    for beat in beats:
        attack = float(zoom_cfg["attack"])
        hold = float(zoom_cfg["hold"])
        release = float(zoom_cfg["release"])
        target = float(zoom_cfg["punch_in"] if zoom_mode == "in" else zoom_cfg["punch_out"])
        reason = {
            "hook": "Hook zoom στο πρώτο δευτερόλεπτο",
            "error": f"Έμφαση στο «{beat['word']}»",
            "keyword": f"Zoom σε τεχνικό όρο «{beat['word']}»",
            "comedy": f"Zoom στη λέξη «{beat['word']}»",
            "positive": f"Zoom σε θετική λέξη «{beat['word']}»",
            "reveal": f"Zoom πριν από «{beat['word']}»",
            "sentence": "Zoom στην αρχή πρότασης",
        }.get(beat["kind"], "Zoom")
        if beat["kind"] == "hook" and beat["word"]:
            reason = f"Hook στην πρώτη λέξη «{beat['word']}»"
        events.append(
            {
                "time": beat["time"],
                "duration": round(attack + hold + release, 3),
                "type": "zoom",
                "asset": None,
                "params": {
                    "mode": zoom_mode,
                    "rest": float(zoom_cfg["rest"]),
                    "target": target,
                    "attack": attack,
                    "hold": hold,
                    "release": release,
                },
                "reason": reason,
            }
        )
        sfx_name, sfx_reason = _sfx_for(beat, vibe, comedy_left)
        sfx_path = ROOT / cfg["sfx"]["dir"] / f"{sfx_name}.wav"
        if sfx_path.is_file():
            events.append(
                {
                    "time": beat["time"],
                    "duration": 0.4,
                    "type": "sfx",
                    "asset": str(sfx_path.relative_to(ROOT)).replace("\\", "/"),
                    "params": {"name": sfx_name, "volume_db": float(cfg["sfx"]["volume_db"])},
                    "reason": sfx_reason,
                }
            )
        allow_auto = bool(cfg["overlays"].get("enabled", True)) and cfg["overlays"].get("auto", True) is not False
        asset = (
            _asset_for(
                beat["word"],
                allow_auto,
                allow_emoji=bool(cfg["overlays"].get("emoji", True)),
            )
            if beat["word"]
            else None
        )
        if asset and beat["time"] - last_overlay >= gap * 1.4 and beat["kind"] in {"keyword", "error", "positive", "comedy", "reveal"}:
            x, y = _place(overlay_index, face, cfg)
            events.append(
                {
                    "time": round(beat["time"], 3),
                    "duration": float(cfg["overlays"]["duration"]),
                    "type": "overlay",
                    "asset": asset,
                    "params": {
                        "x": x,
                        "y": y,
                        "size": int(cfg["overlays"]["size"]),
                        "pop": float(cfg["overlays"]["pop"]),
                    },
                    "reason": f"Αυτοκόλλητο δίπλα στο «{beat['word']}»",
                }
            )
            last_overlay = beat["time"]
            overlay_index += 1
            # A sticker gets a pop instead of a second sound on the same frame.
            for event in events:
                if event["type"] == "sfx" and abs(event["time"] - beat["time"]) < 0.05 and event["params"].get("name") not in {"error", "scratch", "boom", "riser"}:
                    pop = ROOT / cfg["sfx"]["dir"] / "pop.wav"
                    if pop.is_file():
                        event["asset"] = str(pop.relative_to(ROOT)).replace("\\", "/")
                        event["params"]["name"] = "pop"
                        event["reason"] = "Pop στην είσοδο του αυτοκόλλητου"
        if (
            not reveal_used
            and beat["kind"] == "reveal"
            and beat["time"] > float(cut_info["duration"]) * 0.35
        ):
            riser = ROOT / cfg["sfx"]["dir"] / "riser.wav"
            riser_time = round(max(0.0, beat["time"] - 0.55), 3)
            if riser.is_file() and all(abs(riser_time - event["time"]) > 0.45 or event["type"] != "sfx" for event in events):
                events.append(
                    {
                        "time": riser_time,
                        "duration": 0.7,
                        "type": "sfx",
                        "asset": str(riser.relative_to(ROOT)).replace("\\", "/"),
                        "params": {"name": "riser", "volume_db": float(cfg["sfx"]["volume_db"]) - 2},
                        "reason": f"Μικρό riser πριν από το «{beat['word']}»",
                    }
                )
                reveal_used = True
        if cfg.get("extras", {}).get("flash") and beat["kind"] == "error":
            events.append(
                {
                    "time": beat["time"],
                    "duration": 0.08,
                    "type": "flash",
                    "asset": None,
                    "params": {},
                    "reason": "Σύντομο flash σε δυνατό σημείο",
                }
            )
        if cfg.get("extras", {}).get("shake") and beat["kind"] in {"error", "comedy"}:
            events.append(
                {
                    "time": beat["time"],
                    "duration": 0.18,
                    "type": "shake",
                    "asset": None,
                    "params": {"pixels": 10},
                    "reason": "Μικρό shake",
                }
            )
        zoom_mode = "out" if zoom_mode == "in" else "in"

    zoom_window = zoom_cfg.get("intro_only_seconds")
    sfx_window = cfg["sfx"].get("intro_only_seconds")
    if zoom_window is not None:
        events = [e for e in events if e["type"] != "zoom" or e["time"] <= float(zoom_window)]
    if sfx_window is not None:
        events = [e for e in events if e["type"] != "sfx" or e["time"] <= float(sfx_window)]
    files = cfg["sfx"].get("files") or {}
    if files:
        fallback = files.get("whoosh")
        for event in events:
            if event["type"] != "sfx":
                continue
            kind = event["params"]["name"]
            chosen = files.get(kind) or fallback
            # A list rotates (after spacing) so the same sound doesn't repeat back to back.
            if isinstance(chosen, list):
                event["rotate"] = chosen
                chosen = chosen[0]
            if chosen and (ROOT / chosen).is_file():
                event["asset"] = str(chosen).replace("\\", "/")
                event["params"]["name"] = Path(chosen).stem
    intro = cfg["sfx"].get("intro_asset")
    if intro and (ROOT / intro).is_file():
        for event in events:
            if event["type"] == "sfx" and event["time"] <= 1.5:
                event["asset"] = str(intro).replace("\\", "/")
                event["params"]["name"] = Path(intro).stem
                event["params"]["volume_db"] = float(cfg["sfx"].get("intro_volume_db", cfg["sfx"]["volume_db"]))
                event["reason"] = "Whoosh στο άνοιγμα (Pixabay)"
    if cfg["sfx"].get("auto", True) is False:
        events = [e for e in events if e["type"] != "sfx" or e["time"] <= 1.5]
    events += _extra_sfx(words, cfg["sfx"].get("extra") or [])
    if cfg["overlays"].get("enabled", True):
        events += _extra_overlays(words, cfg["overlays"].get("extra") or [], cfg, face)
    min_gap = cfg["sfx"].get("min_gap")
    if min_gap:
        # Phrase-anchored sounds and the opening whoosh win; automatic ones fill the gaps.
        sounds = [e for e in events if e["type"] == "sfx"]
        sounds.sort(key=lambda e: (not (e.get("pinned") or e["time"] <= 1.5), e["time"]))
        kept_times: list[float] = []
        keep_ids = set()
        for event in sounds:
            if all(abs(event["time"] - t) >= float(min_gap) for t in kept_times):
                kept_times.append(event["time"])
                keep_ids.add(id(event))
        events = [e for e in events if e["type"] != "sfx" or id(e) in keep_ids]
        for event in events:
            event.pop("pinned", None)
    rotation_index = 0
    for event in sorted(events, key=lambda e: e["time"]):
        options = event.pop("rotate", None)
        if options and event["time"] > 1.5:
            chosen = options[rotation_index % len(options)]
            rotation_index += 1
            if (ROOT / chosen).is_file():
                event["asset"] = str(chosen).replace("\\", "/")
                event["params"]["name"] = Path(chosen).stem

    events.sort(key=lambda event: (event["time"], event["type"]))
    plan = {
        "density": density,
        "gap": gap,
        "vibe": vibe,
        "face": face,
        "duration": cut_info["duration"],
        "events": events,
    }
    save_json(ROOT / "work" / "edit_plan.json", plan)
    return plan


def print_table(plan: dict) -> None:
    print(f"Πλάνο ({plan['density']}, κενό τουλάχιστον {plan['gap']}s) — {len(plan['events'])} γεγονότα")
    print(f"{'χρόνος':<8} {'τύπος':<10} {'διάρκεια':<10} {'asset':<28} λόγος")
    for event in plan["events"]:
        asset = Path(event["asset"]).name if event.get("asset") else "-"
        print(
            f"{event['time']:<8.2f} {event['type']:<10} {event['duration']:<10.2f} {asset:<28} {event['reason']}"
        )


def main() -> dict:
    plan = build_plan()
    print_table(plan)
    return plan


if __name__ == "__main__":
    main()
