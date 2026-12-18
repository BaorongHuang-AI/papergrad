"""Arbitrate pre-send ID questions using roster names as the tiebreaker.

Inputs: <workdir>/ocr_results.jsonl (post-teacher-corrections),
<workdir>/id_verify.jsonl (verify_ids.py re-reads), the email form, and the
roster (userinfo/roster.xlsx, 学号->姓名). Name policy follows
match_roster: exact/contains/reversed matches are strong; edit-distance-1
names count only with digit corroboration (the two ID reads within le<=2).

  A agreed      both reads agree exactly -> sendable (name mismatches vs the
                roster are reported informationally; digits are double-read).
  B contested   OCR id is form-valid but the VL re-read differs.
                keep    name supports the OCR id (above policy)
                fix     name supports the VL id instead and it is form-valid
                hold    neither -- held from sending (needs teacher ruling)
  D recovery    OCR id is NOT in the form but the VL re-read IS.
                fix to the VL id (id_fixed:verify, same record pattern as
                apply_manual_ids) when the name supports it; else leave
                (no email on file either way).
Fixes pass a final-state collision check (one page per ID), same as
apply_manual_ids.

Dry run by default; --apply writes the fixes into <workdir>/ocr_results.jsonl
(rerun `run.py --stage report` afterwards). Prints the resulting send/hold plan.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import store
from match_roster import le, load_roster, name_relation, norm_name
from send_emails import load_contacts

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ID_FIX_FLAGS = re.compile(r"^id_(fixed|reverted):")
SALVAGE_ID = re.compile(r'"id_read":\s*"(\d+)"')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default="work")
    ap.add_argument("--form", default=None,
                    help="email-list xlsx defining 'in the form' (default: "
                         "send_emails.XLSX, the collection form)")
    ap.add_argument("--apply", action="store_true",
                    help="write the arbitration fixes into ocr_results.jsonl")
    args = ap.parse_args()
    workdir = Path(args.workdir)
    ocr_path = workdir / "ocr_results.jsonl"

    if args.form:
        import send_emails
        send_emails.XLSX = Path(args.form)
    roster = {r["sid"]: r["name"] for r in load_roster()}
    contacts, _ = load_contacts()
    ocr = store.load(ocr_path)
    ver = store.load(workdir / "id_verify.jsonl")

    def sid_of(key):
        return (ocr[key].get("data") or {}).get("student_id") or ""

    def name_of(key):
        return norm_name((ocr[key].get("data") or {}).get("name"))

    def vl_of(key):
        v = ver.get(key)
        if v and v.get("status") == "ok":
            return (v.get("data") or {}).get("vl_id") or ""
        # a failed verify sometimes still read the digits (unparseable JSON):
        # salvage "id_read" from the captured error text.
        if v:
            m = SALVAGE_ID.search((v.get("review_reasons") or [""])[0])
            if m:
                return m.group(1)
        return None

    def name_supports(key, sid):
        """(relation, ok) -- does the page name support claiming `sid`?"""
        nm, rs = name_of(key), roster.get(sid, "")
        if not nm or not rs:
            return None, False
        rel = name_relation(nm, rs)
        if rel in ("exact", "contains", "reversed"):
            return rel, True
        if rel == "edit1" and vl_of(key) is not None \
                and le(vl_of(key), sid) <= 2:
            return rel, True  # edit-1 name only with digit corroboration
        return rel, False

    fixes, holds, send_ok, name_mismatch_a = {}, [], [], []
    for key in sorted(ocr):
        sid, vl = sid_of(key), vl_of(key)
        corrected = any(f.startswith("id_fixed:") for f in ocr[key].get("flags", []))
        if vl is not None and vl == sid:
            send_ok.append(key)
            # informational: name disagrees with the roster for this id
            if (not corrected and sid in roster and name_of(key)
                    and name_of(key) != roster[sid]):
                name_mismatch_a.append((key, sid, name_of(key), roster[sid]))
            continue
        if sid in contacts:  # B contested (or teacher-ruled)
            if corrected:
                send_ok.append(key)  # teacher already ruled
                continue
            rel, ok = name_supports(key, sid)
            if ok:
                print(f"[B keep ] {key[0]} p{key[1]}: sid={sid} (vl={vl!r}) "
                      f"name relation {rel}")
                send_ok.append(key)
                continue
            if vl in contacts:
                rel2, ok2 = name_supports(key, vl)
                if ok2:
                    print(f"[B->vl  ] {key[0]} p{key[1]}: {sid} -> {vl} "
                          f"(name relation {rel2} supports the vl read)")
                    fixes[key] = vl
                    continue
            print(f"[B HOLD ] {key[0]} p{key[1]}: sid={sid} (vl={vl!r}) "
                  f"name={name_of(key)!r} roster[ocr]={roster.get(sid)!r} "
                  f"roster[vl]={roster.get(vl or '', '')!r} -> held from send")
            holds.append(key)
        elif vl in contacts:  # D recovery
            rel, ok = name_supports(key, vl)
            if ok:
                print(f"[D fix  ] {key[0]} p{key[1]}: {sid or '(none)'} -> {vl} "
                      f"(vl read, name relation {rel})")
                fixes[key] = vl
            else:
                print(f"[D skip ] {key[0]} p{key[1]}: vl={vl} name={name_of(key)!r} "
                      f"roster={roster.get(vl, '')!r} -> no name support, left as-is")

    # final-state collision check (apply fixes virtually, current claims first)
    claims = {}
    for key in ocr:
        if sid_of(key):
            claims.setdefault(sid_of(key), []).append(key)
    for key, sid in fixes.items():
        old = sid_of(key)
        if old and key in claims.get(old, []):
            claims[old].remove(key)
        claims.setdefault(sid, []).append(key)
    problems = [s for s, pages in claims.items() if len(pages) > 1]
    if problems:
        print("\n[arb] NOT applying -- final-state collisions:")
        for s in problems:
            print("   !!", s, claims[s])
        sys.exit(1)

    print(f"\n[arb] sendable now: {len(send_ok)} | to fix: {len(fixes)} | "
          f"held: {len(holds)} | A-name-mismatch (informational): "
          f"{len(name_mismatch_a)}")
    for key, sid, nm, rs in name_mismatch_a:
        print(f"   name? {key[0]} p{key[1]}: sid={sid} page={nm} roster={rs}")
    if not args.apply or not fixes:
        print("[arb] dry run" + ("" if fixes else " (nothing to fix)"))
        return
    for key, sid in sorted(fixes.items()):
        rec = ocr[key]
        od = dict(rec.get("data") or {})
        od.setdefault("student_id_ocr", od.get("student_id", ""))
        od["student_id"] = sid
        flags = [f for f in rec.get("flags", [])
                 if not ID_FIX_FLAGS.match(f) and f != "missing_id"
                 and f != "id_format" and f != "duplicate_id"]
        flags.append("id_fixed:verify")
        review = [f for f in flags if not f.startswith("id_fixed:")]
        rec = dict(rec, data=od, flags=flags, review_reasons=review,
                   status="needs_review" if review else "ok",
                   ts=datetime.datetime.now().isoformat(timespec="seconds"))
        store.append(ocr_path, rec)
        ocr[key] = rec
    store.compact(ocr_path, ocr)
    print(f"[arb] applied {len(fixes)} fixes to {ocr_path}; rerun "
          f"`run.py --stage report` to rebuild CSVs/HTML")


if __name__ == "__main__":
    main()
