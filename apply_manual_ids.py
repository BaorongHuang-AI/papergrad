"""Apply the teacher's manual student-ID corrections to an ocr_results.jsonl.

Source: a corrections workbook (default reports/needs_review.xlsx, column
`corrected_id`) or the CSV variant of the same worklist (reports*/needs_review.csv
with a `correctedid` column -- Excel saves CSV in the local codepage, so both
utf-8-sig and gbk are tried). Applies the same record pattern as
correct_ids.py --apply: student_id=<corrected>, original kept as
student_id_ocr, flag id_fixed:manual (informational, not a review reason).
Target store: --ocr (default work/ocr_results.jsonl; e.g. work_w3/ for a
translation batch).

Extra explicit decisions (resolved with the teacher after collisions between
a correction and an earlier automated claim) can be passed with repeatable
  --set stem:page:SID        assign SID to that page
  --set stem:page:-          revert the page to unmatched (missing_id,
                             teacher follow-up; the handwritten read is kept
                             in student_id_ocr / work/id_verify.jsonl)
Collisions are checked on the FINAL state, so a --set that frees or reassigns
a contested ID is applied together with the xlsx corrections in one pass.

Safety checks before writing anything:
  - assigned IDs must conform to the school ID format (ocr.ID_RE)
  - after all corrections, no two pages may share a student_id
Pages listed without a corrected_id (unidentified) are left untouched.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import openpyxl

import store
from ocr import ID_RE

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

XLSX = Path("reports/needs_review.xlsx")
OCR_PATH = Path("work/ocr_results.jsonl")
ID_FLAGS = {"missing_id", "id_format", "duplicate_id"}
ID_PATTERN = ID_RE.pattern


def load_corrections(path):
    """-> [((stem, page), corrected_id)] for rows with a correction.
    Accepts the xlsx (column corrected_id) or the CSV variant (column
    correctedid / corrected_id; read as utf-8-sig, falling back to gbk)."""
    if str(path).lower().endswith(".csv"):
        import csv
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = Path(path).read_text(encoding="gbk")
        rows = list(csv.reader(text.splitlines()))
        header = [c.strip() for c in rows[0]]
        i_pdf, i_page = header.index("pdf"), header.index("page")
        fix_cols = [i for i, h in enumerate(header)
                    if h.replace("_", "").lower() == "correctedid"]
        i_fix = fix_cols[0]
        out = []
        for r in rows[1:]:
            if len(r) <= i_fix or not r[i_fix].strip():
                continue
            sid = re.sub(r"\D", "", r[i_fix])
            out.append(((r[i_pdf].strip(), int(r[i_page])), sid))
        return out
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    header = [str(c or "").strip() for c in rows[0]]
    i_pdf, i_page = header.index("pdf"), header.index("page")
    i_fix = header.index("corrected_id")
    out = []
    for r in rows[1:]:
        if r[i_fix] is None:
            continue
        sid = re.sub(r"\D", "", str(r[i_fix]))
        out.append(((str(r[i_pdf]).strip(), int(r[i_page])), sid))
    return out


def parse_set(spec):
    stem, page, sid = spec.rsplit(":", 2)
    sid = "" if sid in ("-", "") else sid
    return (stem.strip(), int(page)), sid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write corrections into work/ocr_results.jsonl")
    ap.add_argument("--xlsx", default=str(XLSX),
                    help="corrections workbook or needs_review.csv "
                         "(needs a corrected_id/correctedid column)")
    ap.add_argument("--ocr", default=str(OCR_PATH),
                    help="ocr_results.jsonl to update (e.g. work_w3/ocr_results.jsonl)")
    ap.add_argument("--set", action="append", default=[], metavar="STEM:PAGE:SID",
                    help="explicit decision; SID '-' reverts to unmatched")
    args = ap.parse_args()

    ocr_path = Path(args.ocr)
    ocr = store.load(ocr_path)
    corrections = load_corrections(Path(args.xlsx))
    desired = dict(corrections)
    for spec in args.set:
        key, sid = parse_set(spec)
        desired[key] = sid
    print(f"[manual] {len(corrections)} xlsx corrections from {args.xlsx}, "
          f"{len(args.set)} explicit --set decisions")

    # --- validate everything before touching the store ---
    problems, todo = [], []
    for key, sid in sorted(desired.items()):
        if key not in ocr:
            problems.append(f"{key}: no such page in ocr_results")
            continue
        if sid and not re.fullmatch(ID_PATTERN, sid):
            problems.append(f"{key}: target id {sid!r} does not match "
                            f"the school ID format ({ID_PATTERN})")
            continue
        cur = (ocr[key].get("data") or {}).get("student_id") or ""
        if sid == cur:
            print(f"[manual] {key[0]} p{key[1]:03d}: already {sid or '(none)'} -- no-op")
            continue
        todo.append((key, sid))

    # collision check over the post-correction state (apply todo virtually)
    claims = {}
    for (stem, page), rec in ocr.items():
        sid = (rec.get("data") or {}).get("student_id") or ""
        if sid:
            claims.setdefault(sid, []).append((stem, page))
    for key, sid in todo:  # apply todo virtually
        old = (ocr[key].get("data") or {}).get("student_id") or ""
        if old and key in claims.get(old, []):
            claims[old].remove(key)
        if sid:
            claims.setdefault(sid, []).append(key)
    for sid, pages in claims.items():
        if len(pages) > 1:
            problems.append(f"id {sid} claimed by 2+ pages after corrections: {pages}")
    if problems:
        print("[manual] NOT applying -- problems:")
        for p in problems:
            print("  !!", p)
        sys.exit(1)

    for key, sid in todo:
        tag = sid if sid else "(revert to unmatched)"
        print(f"[manual] {key[0]} p{key[1]:03d}: -> {tag}")
    print(f"\n[manual] {len(todo)} corrections "
          f"({'apply' if args.apply else 'dry run; rerun with --apply'})")
    if not args.apply:
        return

    for (stem, page), sid in todo:
        rec = ocr[(stem, page)]
        od = dict(rec.get("data") or {})
        od.setdefault("student_id_ocr", od.get("student_id", ""))
        od["student_id"] = sid
        flags = [f for f in rec.get("flags", [])
                 if f not in ID_FLAGS and not f.startswith("id_fixed:")
                 and not f.startswith("id_reverted:")]
        if sid:
            flags.append("id_fixed:manual")
        else:
            flags = ["missing_id", "id_reverted:manual"] + flags
        review = [f for f in flags
                  if not f.startswith(("id_fixed:", "id_reverted:"))]
        rec = dict(rec, data=od, flags=flags, review_reasons=review,
                   status="needs_review" if review else "ok",
                   ts=datetime.datetime.now().isoformat(timespec="seconds"))
        store.append(ocr_path, rec)
        ocr[(stem, page)] = rec
    store.compact(ocr_path, ocr)
    print(f"[manual] applied {len(todo)} corrections to {ocr_path}; "
          f"rerun `run.py --stage report` to rebuild CSVs/HTML")


if __name__ == "__main__":
    main()
