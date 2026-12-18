"""Audit stored OCR records against the school ID format (ocr.ID_RE -- adapt
it there to your institution). Lists every scored page whose student_id
doesn't conform, with pdf/page/name so the teacher can correct it. With
--apply, re-flags those records (id_format -> needs_review) so a report
rebuild puts them on the needs_review.csv worklist; the read itself is kept
verbatim in student_id / student_id_ocr.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import ocr as ocr_mod
import store

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default="work")
    ap.add_argument("--apply", action="store_true",
                    help="append id_format-flagged records for non-conforming IDs")
    args = ap.parse_args()
    ocr_path = Path(args.workdir) / "ocr_results.jsonl"
    ocr = store.load(ocr_path)

    bad = []
    for key in sorted(ocr):
        d = ocr[key].get("data") or {}
        sid = d.get("student_id") or ""
        if sid and not re.fullmatch(ocr_mod.ID_RE, sid):
            bad.append((key, sid, d.get("name", ""), ocr[key].get("flags", [])))
    if not bad:
        print(f"[audit] {ocr_path}: every stored student_id conforms to "
              f"{ocr_mod.ID_RE.pattern}")
        return
    for (stem, page), sid, name, flags in bad:
        print(f"  {stem} p{page:03d}: id={sid!r} name={name or '(none)'} "
              f"flags={flags or '[]'}")
    print(f"[audit] {ocr_path}: {len(bad)} non-conforming student_id(s) "
          f"({'re-flagging with id_format' if args.apply else 'dry run'})")
    if not args.apply:
        return
    for (stem, page), sid, name, _ in bad:
        rec = dict(ocr[(stem, page)])
        flags = [f for f in rec.get("flags", []) if f != "id_format"]
        flags.append("id_format")
        review = [f for f in flags if not f.startswith("id_fixed:")]
        rec = dict(rec, flags=flags, review_reasons=review,
                   status="needs_review" if review else "ok",
                   ts=datetime.datetime.now().isoformat(timespec="seconds"))
        store.append(ocr_path, rec)
        ocr[(stem, page)] = rec
    store.compact(ocr_path, ocr)
    print(f"[audit] re-flagged {len(bad)} record(s); rerun `run.py --stage report` "
          f"so needs_review.csv lists them")


if __name__ == "__main__":
    main()
