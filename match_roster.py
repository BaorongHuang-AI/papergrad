"""Match page records against the student roster (userinfo/roster.xlsx).

Two jobs:
  1. AUDIT every page whose current student_id exists in the roster: does the
     OCR'd name agree with the roster name for that ID? Disagreements are
     potential wrong-identity pages (may already have been emailed!) -> manual
     list, never auto-changed.
  2. MATCH pages whose student_id is missing or not in the roster (misread
     digits) by name:
       tier 1 (auto-applied with --apply when unique & collision-free):
         exact name, containment either way (class junk like "三班张三"),
         or exact reversal (OCR read order flipped)
       tier 2 (suggestion only): edit distance 1 -- auto-applied only with
         dual evidence (page digits within le 2 of the candidate ID)
     A roster student claimable by only ONE page; collisions go to the manual
     list.

Pages are never re-assigned when their identity is already settled: skip any
page whose current ID is in the email form (linked to a mailbox), any page in
the batch's email_log (already sent), and any page carrying an id_fixed: flag
(teacher ruling / earlier arbitration).

Outputs <outdir>/unidentified_pages.xlsx (schema-compatible with
needs_review.xlsx: pdf, page, student_id, name, reason, detail, corrected_id
+ suggestion columns) for the teacher to fill in; apply_manual_ids.py
--xlsx <path> --apply consumes it afterwards. Per batch, pass e.g.
--workdir work_w3 --outdir reports_w3.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import openpyxl

import store

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROSTER_XLSX = Path("userinfo/roster.xlsx")
OCR_PATH = Path("work/ocr_results.jsonl")
OUT_XLSX = Path("reports/unidentified_pages.xlsx")


def le(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def norm_name(s):
    return re.sub(r"[^一-鿿]", "", s or "")


def load_roster():
    ws = openpyxl.load_workbook(ROSTER_XLSX, read_only=True,
                                data_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    out = []
    for r in rows[1:]:
        sid = re.sub(r"\D", "", str(r[1] or ""))
        name = norm_name(r[2])
        if sid and name:
            out.append({"sid": sid, "name": name, "cls": str(r[3] or "").strip()})
    return out


def name_relation(a, b):
    """'exact' / 'contains' / 'reversed' / 'edit1' / None (a, b normalized)."""
    if not a or not b:
        return None
    if a == b:
        return "exact"
    if (len(a) >= 2 and a in b) or (len(b) >= 2 and b in a):
        return "contains"
    if a == b[::-1]:
        return "reversed"
    if le(a, b) <= 1:
        return "edit1"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write confident matches into the ocr_results.jsonl")
    ap.add_argument("--workdir", default="work",
                    help="batch workdir holding ocr_results.jsonl + email_log.jsonl")
    ap.add_argument("--outdir", default="reports",
                    help="outdir for the unidentified_pages.xlsx worklist")
    ap.add_argument("--form", default=None,
                    help="email-list xlsx whose IDs count as 'settled' "
                         "(default: send_emails.XLSX, the collection form)")
    args = ap.parse_args()

    global OCR_PATH, OUT_XLSX
    OCR_PATH = Path(args.workdir) / "ocr_results.jsonl"
    OUT_XLSX = Path(args.outdir) / "unidentified_pages.xlsx"

    roster = load_roster()
    by_sid = {s["sid"]: s for s in roster}
    ocr = store.load(OCR_PATH)

    # identity already settled -> never re-assign these pages
    from send_emails import load_contacts
    if args.form:
        import send_emails
        send_emails.XLSX = Path(args.form)
    contacts, _ = load_contacts()
    log_path = Path(args.workdir) / "email_log.jsonl"
    sent_keys = {(r.get("pdf"), r.get("page")) for r in store.load(log_path).values()
                 if r.get("status") == "sent"} if log_path.exists() else set()

    def settled(key, sid):
        rec = ocr[key]
        return (sid in contacts or key in sent_keys
                or any(f.startswith("id_fixed:") for f in rec.get("flags", [])))

    # pass 1: audit pages whose sid is in the roster
    audit_bad = []
    claimed = {}  # sid -> [keys] over roster-valid pages
    for key, rec in sorted(ocr.items()):
        od = rec.get("data") or {}
        sid = od.get("student_id") or ""
        if sid in by_sid:
            claimed.setdefault(sid, []).append(key)
            rel = name_relation(norm_name(od.get("name")), by_sid[sid]["name"])
            if rel is None and norm_name(od.get("name")):
                alt = [s for s in roster if name_relation(
                    norm_name(od.get("name")), s["name"])]
                audit_bad.append((key, sid, od.get("name"), by_sid[sid]["name"],
                                  [f"{s['name']}({s['sid']})" for s in alt]))

    # pass 2: name-match pages whose sid is missing / not in roster
    proposals, ambiguous, no_match = [], [], []
    for key, rec in sorted(ocr.items()):
        od = rec.get("data") or {}
        sid = od.get("student_id") or ""
        if sid in by_sid or settled(key, sid):
            continue
        pn = norm_name(od.get("name"))
        if not pn:
            no_match.append((key, sid, od.get("name") or "", "no readable name"))
            continue
        t1 = [s for s in roster if name_relation(pn, s["name"])
              in ("exact", "contains", "reversed")]
        t2 = [s for s in roster if name_relation(pn, s["name"]) == "edit1"]
        if len(t1) == 1:
            proposals.append((key, sid, od.get("name"), t1[0], "name:" +
                              name_relation(pn, t1[0]["name"])))
        elif len(t1) > 1:
            ambiguous.append((key, sid, od.get("name"), "ambiguous: " + ", ".join(
                f"{s['name']}({s['sid']},{s['cls']})" for s in t1)))
        elif len(t2) == 1:
            s = t2[0]
            if sid and le(re.sub(r"\D", "", sid), s["sid"]) <= 2:
                proposals.append((key, sid, od.get("name"), s,
                                  f"name:edit1+digits(le={le(sid, s['sid'])})"))
            else:
                ambiguous.append((key, sid, od.get("name"),
                                  f"edit1 only: {s['name']}({s['sid']},{s['cls']})"
                                  f", digits le={le(sid or '', s['sid'])}"))
        elif len(t2) > 1:
            ambiguous.append((key, sid, od.get("name"), "ambiguous edit1: " + ", ".join(
                f"{s['name']}({s['sid']})" for s in t2)))
        else:
            no_match.append((key, sid, od.get("name"), "no roster name match"))

    # collision resolution: a student already claimed (valid sid) or proposed
    # twice can't be auto-assigned
    final_claims = {sid: list(ks) for sid, ks in claimed.items()}
    apply_now, collide = [], []
    for key, sid, raw, stu, why in proposals:
        if final_claims.get(stu["sid"]):
            collide.append((key, sid, raw,
                            f"collision: {stu['name']}({stu['sid']}) also on "
                            f"{final_claims[stu['sid']]}"))
        else:
            final_claims.setdefault(stu["sid"], []).append(key)
            apply_now.append((key, sid, raw, stu, why))

    print(f"[roster] {len(roster)} students | pages: {len(ocr)}")
    print(f"[roster] AUDIT name-vs-ID disagreements (already 'valid' IDs): "
          f"{len(audit_bad)}")
    for key, sid, raw, want, alt in audit_bad:
        print(f"  !! {key[0][-8:]} p{key[1]:03d}  id={sid} roster={want} "
              f"page-name={raw!r} name-elsewhere={alt[:3]}")
    print(f"[roster] auto-matchable: {len(apply_now)} | ambiguous/no-match: "
          f"{len(ambiguous) + len(no_match) + len(collide)} | "
          f"collisions: {len(collide)}")
    for key, sid, raw, stu, why in apply_now:
        print(f"  ++ {key[0][-8:]} p{key[1]:03d}  {sid or '-':>12} -> "
              f"{stu['sid']}  {raw!r} => {stu['name']} ({stu['cls']})  [{why}]")

    manual = ([("id_name_mismatch", k, sid, raw,
                f"ID says {want}; page name matches {alt[:3]}; check who this page is"
                ) for k, sid, raw, want, alt in audit_bad]
              + [("name_ambiguous" if not d.startswith("collision") else "claim_conflict",
                  k, sid, raw, d) for k, sid, raw, d in collide + ambiguous]
              + [("no_name_match", k, sid, raw, d) for k, sid, raw, d in no_match])
    manual.sort(key=lambda r: (r[1][0], r[1][1]))

    write_excel(manual)
    print(f"[roster] wrote {len(manual)} rows to {OUT_XLSX} "
          f"(fill corrected_id, then apply_manual_ids.py --xlsx {OUT_XLSX} --apply)")

    if not args.apply or not apply_now:
        if args.apply:
            print("[roster] nothing to apply" if not apply_now else "")
        else:
            print("[roster] dry run; rerun with --apply to write the "
                  f"{len(apply_now)} confident matches")
        return
    for key, sid, raw, stu, why in apply_now:
        rec = ocr[key]
        od = dict(rec.get("data") or {})
        od["student_id_ocr"] = od.get("student_id_ocr", od.get("student_id", ""))
        od["student_id"] = stu["sid"]
        flags = [f for f in rec.get("flags", [])
                 if f not in ("missing_id", "id_format", "duplicate_id")
                 and not f.startswith(("id_fixed:", "id_reverted:"))]
        flags.append("id_fixed:roster")
        review = [f for f in flags if not f.startswith(("id_fixed:", "id_reverted:"))]
        rec = dict(rec, data=od, flags=flags, review_reasons=review,
                   status="needs_review" if review else "ok",
                   ts=datetime.datetime.now().isoformat(timespec="seconds"))
        store.append(OCR_PATH, rec)
        ocr[key] = rec
    store.compact(OCR_PATH, ocr)
    print(f"[roster] applied {len(apply_now)} matches to {OCR_PATH}; "
          f"rerun `run.py --stage report` to rebuild CSVs/HTML")


def write_excel(manual):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "unidentified"
    ws.append(["pdf", "page", "student_id", "name", "reason", "detail",
               "corrected_id", "roster_hint"])
    for reason, key, sid, raw, detail in manual:
        ws.append([key[0], key[1], sid or "", raw or "", reason, detail,
                   None, detail])
    widths = [22, 6, 14, 18, 16, 52, 13, 52]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    wb.save(OUT_XLSX)


if __name__ == "__main__":
    main()
