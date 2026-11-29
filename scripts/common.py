"""Shared paths, config, and ffmpeg discovery. User-facing errors are in Greek."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent

FFMPEG_INSTALL = (
    "winget install --id Gyan.FFmpeg -e --scope user "
    "--accept-package-agreements --accept-source-agreements"
)


def load_config() -> dict:
    import yaml

    path = ROOT / "config.yaml"
    if not path.is_file():
        raise SystemExit(f"Λείπει το config.yaml ({path}).")
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise SystemExit("Το config.yaml δεν περιέχει έγκυρες ρυθμίσεις.")
    return data


def save_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_json(path: Path) -> object:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def edit_video() -> Path:
    """Video after phrase/filler trims, falling back to the silence-cut video."""
    trimmed = ROOT / "work" / "edit.mp4"
    return trimmed if trimmed.is_file() else ROOT / "work" / "cut.mp4"


def edit_transcript() -> Path:
    trimmed = ROOT / "work" / "transcript_edit.json"
    return trimmed if trimmed.is_file() else ROOT / "work" / "transcript.json"


def ensure_layout() -> None:
    for relative in (
        "input",
        "assets/sfx",
        "assets/images",
        "assets/fonts",
        "scripts",
        "work",
        "output",
    ):
        (ROOT / relative).mkdir(parents=True, exist_ok=True)


def _winget_binaries() -> dict[str, Path]:
    """Find a user-scope Gyan.FFmpeg install without scanning the whole disk."""
    found: dict[str, Path] = {}
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return found
    links = Path(local) / "Microsoft" / "WinGet" / "Links"
    packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
    for name in ("ffmpeg", "ffprobe"):
        link = links / f"{name}.exe"
        if link.is_file():
            found[name] = link
    if not packages.is_dir():
        return found
    for package in packages.glob("Gyan.FFmpeg*"):
        if not package.is_dir():
            continue
        for exe in package.glob("ffmpeg-*/bin/ffmpeg.exe"):
            found.setdefault("ffmpeg", exe)
            probe = exe.with_name("ffprobe.exe")
            if probe.is_file():
                found.setdefault("ffprobe", probe)
        for exe in package.glob("*/bin/ffmpeg.exe"):
            found.setdefault("ffmpeg", exe)
            probe = exe.with_name("ffprobe.exe")
            if probe.is_file():
                found.setdefault("ffprobe", probe)
    return found


def tool_exe(name: str) -> str:
    """Resolve ffmpeg or ffprobe. Exit with the exact install command if missing."""
    env_key = "FFMPEG_BIN" if name == "ffmpeg" else "FFPROBE_BIN"
    override = os.environ.get(env_key)
    if override and Path(override).is_file():
        return str(Path(override))
    which = shutil.which(name)
    if which:
        return which
    found = _winget_binaries()
    if name in found:
        return str(found[name])
    raise SystemExit(
        "Λείπει το ffmpeg/ffprobe με libass, οπότε σταματάω εδώ.\n"
        "Windows:\n"
        f"  {FFMPEG_INSTALL}\n"
        "macOS:\n"
        "  brew install ffmpeg\n"
        "Ubuntu/Debian:\n"
        "  sudo apt update && sudo apt install -y ffmpeg\n"
        "Μετά κλείσε και ξανάνοιξε το terminal."
    )


def run_cmd(cmd: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def require_ok(result: subprocess.CompletedProcess[str], what: str) -> None:
    if result.returncode == 0:
        return
    tail = (result.stderr or result.stdout or "").strip()
    if len(tail) > 2500:
        tail = tail[-2500:]
    raise SystemExit(f"Απέτυχε: {what}\n{tail}")


def resolve_input(cfg: dict) -> Path:
    raw = Path(cfg.get("input") or "")
    path = raw if raw.is_absolute() else ROOT / raw
    if path.is_file():
        return path
    candidates: list[Path] = []
    for folder in (ROOT / "input", ROOT):
        if not folder.is_dir():
            continue
        for pattern in ("*.mp4", "*.mov", "*.MOV", "*.mkv", "*.webm", "*.m4v"):
            candidates.extend(p for p in folder.glob(pattern) if p.is_file() and "output" not in p.parts and "work" not in p.parts)
    # De-duplicate and ignore derived files.
    unique: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        if resolved.parent == (ROOT / "work").resolve() or resolved.parent == (ROOT / "output").resolve():
            continue
        seen.add(resolved)
        unique.append(candidate)
    if len(unique) == 1:
        print(f"Το config δείχνει σε αρχείο που δεν υπάρχει. Χρησιμοποιώ το {unique[0].relative_to(ROOT)}.")
        return unique[0]
    raise SystemExit(
        f"Δεν βρίσκω το βίντεο ({path}). Βάλ' το στο input/ και γράψε τη διαδρομή στο config.yaml."
    )
