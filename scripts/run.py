"""Run the reel pipeline. Stops at the transcript, then again at the edit plan.

Examples:
  .\\.venv\\Scripts\\python.exe scripts\\run.py
  .\\.venv\\Scripts\\python.exe scripts\\run.py --apply-review
  .\\.venv\\Scripts\\python.exe scripts\\run.py --approve-transcript
  .\\.venv\\Scripts\\python.exe scripts\\run.py --approve-transcript --approve-plan
  .\\.venv\\Scripts\\python.exe scripts\\run.py --approve-transcript --approve-plan --preview
"""

from __future__ import annotations

import argparse
import sys

from common import ensure_layout


def main() -> None:
    if sys.version_info < (3, 10):
        raise SystemExit("Χρειάζεται Python 3.10 ή νεότερη.")
    parser = argparse.ArgumentParser(description="Greek short-form reel pipeline")
    parser.add_argument("--force-transcribe", action="store_true")
    parser.add_argument("--apply-review", action="store_true")
    parser.add_argument("--approve-transcript", action="store_true")
    parser.add_argument("--approve-plan", action="store_true")
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()

    ensure_layout()
    from setup_assets import main as setup_main

    setup_main()
    from probe import main as probe_main

    info = probe_main()
    if not info["is_9_16"]:
        print(
            "Το βίντεο δεν είναι 9:16. Δεν διαλέγω crop ή μπάρες μόνος μου. "
            "Πες μου cover ή pad. Συνεχίζω μόνο με καθάρισμα ήχου και απομαγνητοφώνηση."
        )
    from cleanup import main as cleanup_main

    cleanup_main()
    from transcribe import apply_review, transcribe

    if args.apply_review:
        apply_review()
    else:
        transcribe(force=args.force_transcribe)

    if not args.approve_transcript:
        print(
            "\nCHECKPOINT — απομαγνητοφώνηση.\n"
            "Διόρθωσε το work/transcript_review.txt (ή στείλε μου το κείμενο) και μετά τρέξε:\n"
            "  .\\.venv\\Scripts\\python.exe scripts\\run.py --apply-review --approve-transcript"
        )
        return

    from trim import main as trim_main

    trim_main()
    from subtitles import main as subtitles_main

    subtitles_main()
    from plan import main as plan_main

    plan_main()
    if not args.approve_plan:
        print(
            "\nCHECKPOINT — πλάνο.\n"
            "Άλλαξε το work/edit_plan.json αν κάτι δεν σου αρέσει και μετά τρέξε:\n"
            "  .\\.venv\\Scripts\\python.exe scripts\\run.py --approve-transcript --approve-plan"
        )
        return

    from render import render

    render(preview=args.preview)
    if args.preview:
        print("Preview έτοιμο: output/preview.mp4 (πρώτα 15 δευτερόλεπτα).")
        return
    from qa import main as qa_main

    qa_main()


if __name__ == "__main__":
    main()
