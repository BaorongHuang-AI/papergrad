"""Decide + apply student-ID corrections from two independent reads.

Inputs per page: O = OCR id (work/ocr_results.jsonl, scale-2 extraction pass)
and V = focused digit re-read (work/id_verify.jsonl, scale-3 verify pass).
Form IDs (with email) from the xlsx. A page may claim a form ID F as:

  vl_exact   (0)  V == F                 -- fresh read hits the form exactly
  ocr_exact  (1)  O == F                 -- unless V contradicts (le(V,F) > 2)
  vl_fuzzy   (2)  unique-best le(V,F)<=2 -- unless O contradicts
  ocr_fuzzy  (3)  unique-best le(O,F)<=2 -- unless V contradicts (needs the
                                            verify pass; this is what p045
                                            broke: a birthday within le 2)

Birthday veto: any digit string parsing as a plausible YYYYMMDD can never
establish identity. Each form ID is claimable by ONE page; conflicts hold
both. Decisions -> work/id_decisions.jsonl (audit). --apply appends corrected
records to work/ocr_results.jsonl (student_id=F, original kept as
student_id_ocr, flag id_fixed:<source>; informational, not a review reason).
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import send_emails
import store

OCR_PATH = Path("work/ocr_results.jsonl")
IDV_PATH = Path("work/id_verify.jsonl")
DEC_PATH = Path("work/id_decisions.jsonl")

PRIORITY = {"vl_exact": 0, "ocr_exact": 1, "vl_fuzzy": 2, "ocr_fuzzy": 3}
# Flags that stop being a problem once the ID is settled.
ID_FLAGS = {"missing_id", "id_format", "duplicate_id"}


def le(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def unique_near(s, form_ids):
    """The form ID uniquely closest to s within le 2, or None."""
    if not s:
        return None
    cands = sorted((le(s, f), f) for f in form_ids
                   if abs(len(s) - len(f)) <= 2 and le(s, f) <= 2)
    if not cands or (len(cands) > 1 and cands[0][0] == cands[1][0]):
        return None
    return cands[0][1]


def is_birthday(s):
    if len(s) != 8:
        return False
    y, m, d = int(s[:4]), int(s[4:6]), int(s[6:8])
    return 1990 <= y <= 2012 and 1 <= m <= 12 and 1 <= d <= 31


def decide(ocr, idv, form_ids):
    """-> {key: {ocr_id, vl_id, others, claim(F or None), source, reason}}"""
    decisions = {}
    for key, ocr_rec in sorted(ocr.items()):
        od = ocr_rec.get("data") or {}
        O = od.get("student_id") or ""
        vrec = idv.get(key)
        V = ((vrec or {}).get("data") or {}).get("vl_id") or ""
        others = ((vrec or {}).get("data") or {}).get("other_numbers") or []
        vl_ok = bool(vrec and vrec.get("status") == "ok" and vrec.get("data"))
        bd = {s for s in {O, V, *others} if is_birthday(s)}

        cands = []  # (priority, F, source)
        if vl_ok and V and V in form_ids:
            cands.append((0, V, "vl_exact"))
        if O and O in form_ids:
            if vl_ok and V and le(V, O) > 2:
                pass  # fresh read points elsewhere -- do not trust old OCR
            else:
                cands.append((1, O, "ocr_exact"))
        if vl_ok and V and V not in bd:
            F = unique_near(V, form_ids)
            # A clean-digit OCR read pointing elsewhere vetoes; a junk-prefixed
            # one (id_format stuff like "30号260010230") carries no signal.
            o_clean = O.isdigit() if O else False
            if F and not (o_clean and O not in bd and O != V and le(O, F) > 2):
                cands.append((2, F, "vl_fuzzy"))
        if O and O not in bd:
            F = unique_near(O, form_ids)
            if F and (not vl_ok or not V or V == O or le(V, F) <= 2):
                src = "ocr_fuzzy"
                if not vl_ok or not V:
                    # No second opinion available: exact claims above are fine,
                    # fuzzy ones were the whole point of verifying -- hold.
                    cands = [c for c in cands if c[2] != src]
                else:
                    cands.append((3, F, src))

        cands.sort(key=lambda c: c[0])
        best = [c for c in cands if c[0] == cands[0][0]] if cands else []
        claim, source, reason = None, "", ""
        if len({c[1] for c in cands}) > 1:
            reason = "ambiguous_own"  # two reads point at different students
        elif len({c[1] for c in best}) > 1:
            reason = "ambiguous_own"
        elif best:
            claim, source = best[0][1], best[0][2]
        elif not O and not V:
            reason = "no_id_anywhere"
        elif O in bd or (vl_ok and V in bd and not O):
            reason = "wrote_birthday"
        elif O and O in form_ids and vl_ok and V and le(V, O) > 2:
            reason = "contradicted"
        elif (O and unique_near(O, form_ids)) or (V and unique_near(V, form_ids)):
            reason = "unverified"  # fuzzy candidate but the other read objects
        else:
            reason = "no_match"
        decisions[key] = {"pdf": key[0], "page": key[1],
                          "ocr_id": O, "vl_id": V, "others": others,
                          "birthdays": sorted(bd), "claim": claim,
                          "source": source, "reason": reason}
    return decisions


def resolve_claims(decisions):
    """One form ID per page. A weaker claim (higher priority number) loses to a
    stronger one; equally strong claims mean we cannot tell the pages apart and
    both are held."""
    order = sorted(decisions, key=lambda k: (PRIORITY.get(decisions[k]["source"], 99),
                                             decisions[k]["ocr_id"] or "", k))
    claimed = {}
    for key in order:
        d = decisions[key]
        if not d["claim"]:
            continue
        F = d["claim"]
        if F not in claimed:
            claimed[F] = key
            continue
        other = claimed[F]
        weaker = [k for k in (key, other)
                  if PRIORITY.get(decisions[k]["source"], 99)
                  > PRIORITY.get(decisions[other]["source"], 99)]
        losers = weaker or [key, other]
        for k in losers:
            decisions[k]["claim"] = None
            decisions[k]["reason"] = f"claim_conflict:{F}"
            decisions[k]["source"] = ""
        claimed.pop(F)
        for k in (key, other):
            if k not in losers and decisions[k]["claim"]:
                claimed[F] = k


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write corrections into work/ocr_results.jsonl")
    args = ap.parse_args()

    ocr = store.load(OCR_PATH)
    idv = store.load(IDV_PATH) if IDV_PATH.exists() else {}
    if not idv:
        sys.exit(f"no verification results -- run verify_ids.py first")
    contacts, _ = send_emails.load_contacts()
    form_ids = set(contacts)

    decisions = decide(ocr, idv, form_ids)
    resolve_claims(decisions)

    store.compact(DEC_PATH, decisions)  # plain dict; reuse JSONL writer
    n = {s: 0 for s in PRIORITY}
    held = {}
    changes = 0
    for key, d in sorted(decisions.items()):
        if d["claim"]:
            n[d["source"]] += 1
            if d["claim"] != d["ocr_id"]:
                changes += 1
        else:
            held[d["reason"].split(":")[0]] = held.get(d["reason"].split(":")[0], 0) + 1
        tag = d["claim"] or d["reason"]
        print(f"{key[0]} p{key[1]:03d}  ocr={d['ocr_id'] or '-':<10} "
              f"vl={d['vl_id'] or '-':<10} -> {tag} "
              f"({d['source']}{', bd' + str(d['birthdays']) if d['birthdays'] else ''})")

    print(f"\n[decide] claims: {n} | corrections to apply: {changes} | "
          f"held: {held}")
    if not args.apply:
        print("[decide] dry run; rerun with --apply to write corrections")
        return

    for (stem, page), d in sorted(decisions.items()):
        rec = ocr[(stem, page)]
        od = rec.get("data") or {}
        if not d["claim"] or d["claim"] == od.get("student_id"):
            continue
        od = dict(od)
        od["student_id_ocr"] = od.get("student_id", "")
        od["student_id"] = d["claim"]
        flags = [f for f in rec.get("flags", []) if f not in ID_FLAGS]
        flags.append(f"id_fixed:{d['source']}")
        rec = dict(rec, data=od, flags=flags, review_reasons=list(flags[:-1]),
                   status="needs_review" if flags[:-1] else "ok",
                   ts=datetime.datetime.now().isoformat(timespec="seconds"))
        store.append(OCR_PATH, rec)
        ocr[(stem, page)] = rec
    store.compact(OCR_PATH, ocr)
    print(f"[decide] applied {changes} corrections to {OCR_PATH}")


if __name__ == "__main__":
    main()
