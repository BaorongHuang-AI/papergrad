"""Build CSV reports from work/ocr_results.jsonl + work/eval_results.jsonl.

All CSVs are utf-8-sig (BOM) so Excel renders the Chinese text correctly,
with internal newlines flattened to a single space.
"""

import csv
import statistics
from collections import Counter
from pathlib import Path

import schemas
import store

ERROR_TYPES = ["grammar", "spelling", "word_choice", "fluency",
               "punctuation", "capitalization"]
TR_ERROR_TYPES = schemas.TR_ERROR_TYPES

SUMMARY_HEADER = [
    "pdf", "page", "student_id", "name", "word_count", "blank_page",
    "needs_review", "review_reasons",
    "content", "organization", "language_accuracy", "vocabulary_fluency",
    "total", "error_count",
    *[f"n_{t}" for t in ERROR_TYPES],
    "strengths_zh", "overall_comment_zh", "ocr_model", "scorer_model",
    "essay_text",
]
SUMMARY_HEADER_TR = [
    "pdf", "page", "student_id", "name", "word_count", "blank_page",
    "needs_review", "review_reasons",
    "score", "band", "error_count",
    *[f"n_{t}" for t in TR_ERROR_TYPES],
    "strengths_zh", "overall_comment_zh", "ocr_model", "scorer_model",
    "translation_text",
]
SUMMARY_HEADER_CET = [
    "pdf", "page", "student_id", "name", "word_count", "blank_page",
    "needs_review", "review_reasons",
    "score", "band", "band_comment_zh", "deductions",
    "content_zh", "language_zh", "structure_zh",
    "error_count",
    *[f"n_{t}" for t in ERROR_TYPES],
    "strengths_zh", "overall_comment_zh", "ocr_model", "scorer_model",
    "essay_text",
]
ERRORS_HEADER = ["student_id", "name", "pdf", "page", "seq", "error_type",
                 "original", "corrected", "explanation_zh"]
REVIEW_HEADER = ["pdf", "page", "student_id", "name", "reason", "detail"]


def build_reports(ocr_results, eval_results, outdir, log=print, task="essay"):
    from match_roster import load_roster
    try:  # display name: roster (by student_id) is authoritative over OCR
        roster_name = {s["sid"]: s["name"] for s in load_roster()}
    except Exception:
        roster_name = {}
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    translation = task == "translation"
    cet = task == "essay_cet"
    banded = translation or cet  # single 0-15 score + band instead of subscores
    error_types = TR_ERROR_TYPES if translation else ERROR_TYPES
    summary_rows, error_rows, review_rows = [], [], []

    for (stem, page), ocr_rec in sorted(ocr_results.items()):
        ocr_data = ocr_rec.get("data") or {}
        sid = ocr_data.get("student_id", "")
        name = roster_name.get(sid) or ocr_data.get("name", "")
        eval_rec = eval_results.get((stem, page))
        eval_data = (eval_rec or {}).get("data") or {}
        scorer_model = (eval_rec or {}).get("model", "")

        reasons = []
        for rec in (ocr_rec, eval_rec):
            if rec:
                reasons.extend(rec.get("review_reasons") or [])
        blank = bool(ocr_data.get("blank_page"))
        word_count = len(ocr_data.get("text", "").split()) if ocr_data.get("text") else 0

        type_counts = Counter(e["type"] for e in eval_data.get("errors", []))
        if translation:
            score_cols = [eval_data.get("score", ""), eval_data.get("band", "")]
        elif cet:
            ded = "；".join(f"{d['type']} -{d['points']} {d['note_zh']}"
                           for d in eval_data.get("deductions", []))
            dims = eval_data.get("dimensions", {})
            score_cols = [
                eval_data.get("score", ""), eval_data.get("band", ""),
                eval_data.get("band_comment_zh", ""), ded or "",
                *[
                    dims.get("content_zh", ""), dims.get("language_zh", ""),
                    dims.get("structure_zh", ""),
                ],
            ]
        else:
            subs = eval_data.get("subscores", {})
            score_cols = [
                subs.get("content", ""), subs.get("organization", ""),
                subs.get("language_accuracy", ""),
                subs.get("vocabulary_fluency", ""),
                eval_data.get("total", ""),
            ]
        summary_rows.append([
            stem, page, sid, name, word_count, blank,
            "yes" if reasons else "no", "; ".join(reasons),
            *score_cols,
            len(eval_data.get("errors", [])),
            *[type_counts.get(t, 0) for t in error_types],
            eval_data.get("strengths_zh", ""),
            eval_data.get("overall_comment_zh", ""),
            ocr_rec.get("model", ""), scorer_model,
            ocr_data.get("text", ""),
        ])

        for seq, err in enumerate(eval_data.get("errors", []), 1):
            error_rows.append([sid, name, stem, page, seq, err["type"],
                               err["original"], err["corrected"],
                               err["explanation_zh"]])

        for reason in reasons:
            r, _, detail = reason.partition(":")
            review_rows.append([stem, page, sid, name, r.strip(),
                                detail.strip()])

    header = (SUMMARY_HEADER_TR if translation
              else SUMMARY_HEADER_CET if cet else SUMMARY_HEADER)
    _write_csv(outdir / "summary.csv", header, summary_rows)
    _write_csv(outdir / "errors.csv", ERRORS_HEADER, error_rows)
    _write_csv(outdir / "needs_review.csv", REVIEW_HEADER, review_rows)
    _console_summary(summary_rows, review_rows, log, task)
    return {"summary_rows": len(summary_rows), "error_rows": len(error_rows),
            "review_rows": len(review_rows)}


def _flatten(value):
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def _write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for row in rows:
            w.writerow([_flatten(v) for v in row])


def _console_summary(summary_rows, review_rows, log, task="essay"):
    translation = task == "translation"
    cet = task == "essay_cet"
    banded = translation or cet
    header = (SUMMARY_HEADER_TR if translation
              else SUMMARY_HEADER_CET if cet else SUMMARY_HEADER)
    score_key = "score" if banded else "total"
    col = header.index(score_key)
    scored = [r for r in summary_rows if r[col] != ""]
    log(f"[report] pages: {len(summary_rows)}  scored: {len(scored)}  "
        f"review rows: {len(review_rows)}")
    if scored:
        totals = [int(r[col]) for r in scored]
        log(f"[report] {score_key} score: mean {statistics.mean(totals):.1f}  "
            f"median {statistics.median(totals):.0f}  "
            f"min {min(totals)}  max {max(totals)}")
        if banded:
            bands = Counter(str(r[header.index("band")]) for r in scored)
            ordered = sorted(bands.items(),
                             key=lambda kv: -int(kv[0].split("-")[0]))
            log("[report] bands: "
                + ", ".join(f"{k}={v}" for k, v in ordered))
        else:
            for label in ("content", "organization", "language_accuracy",
                          "vocabulary_fluency"):
                vals = [int(r[header.index(label)]) for r in scored]
                log(f"[report]   {label}: mean {statistics.mean(vals):.1f}")
    reasons = Counter(r[4] for r in review_rows)
    if reasons:
        log("[report] review reasons: "
            + ", ".join(f"{k}={v}" for k, v in reasons.most_common()))
