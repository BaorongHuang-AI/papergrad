"""Pass A: per-page vision OCR -> work/ocr_results.jsonl.

Each record: {pdf, page, status: ok|needs_review|error, attempted, model, ts,
data: {name, student_id, text, blank_page, notes}, flags, review_reasons}.
On failure the error detail (incl. raw model output, if any) is captured in
review_reasons. Blank pages are ok+flagged and never sent to the scorer.
"""

import datetime
import re

import ollama_utils
import prompts
import schemas
import store

# School ID format used to sanity-check OCR'd student IDs. ADAPT THIS to your
# institution (e.g. r"2026\d{6}" for 10-digit IDs starting with 2026).
ID_RE = re.compile(r"\d{10}")
MIN_WORDS = 10


def run_ocr(jobs, results_path, model="qwen3-vl:8b", redo_failed=False,
            keep_alive="30m", log=print, task="essay"):
    """Process every PNG job not yet done. Returns summary dict."""
    results = store.load(results_path)
    ok = needs = errs = 0
    for n, (stem, page, png_path) in enumerate(jobs, 1):
        prev = results.get((stem, page))
        if prev and _done(prev, redo_failed):
            continue
        data, flags, attempted, error = _ocr_one(stem, page, png_path, model,
                                                 keep_alive, prev, task=task)
        rec = _record(stem, page, model, data, flags, attempted, error)
        store.append(results_path, rec)
        results[(stem, page)] = rec
        if rec["status"] == "error":
            errs += 1
        elif rec["status"] == "needs_review":
            needs += 1
        else:
            ok += 1
        log(f"[ocr {n}/{len(jobs)}] {stem} p{page}: {rec['status']}"
            + (f" flags={rec['flags']}" if rec["flags"] else ""))
    n_dupes = _flag_duplicates(results, results_path)
    store.compact(results_path, results)
    return {"processed": ok + needs + errs, "ok": ok, "needs_review": needs,
            "error": errs, "duplicate_pages": n_dupes}


def _done(prev, redo_failed):
    if prev["status"] == "ok":
        return True
    if prev["status"] in ("needs_review", "error"):
        return not redo_failed
    return False


def _ocr_one(stem, page, png_path, model, keep_alive, prev, task="essay"):
    attempted = (prev.get("attempted", 0) if prev else 0) + 1
    if task == "translation":
        system, user = prompts.OCR_SYSTEM_TR, prompts.OCR_USER_TR
    else:
        system, user = prompts.OCR_SYSTEM, prompts.OCR_USER
    try:
        raw = ollama_utils.chat_json(
            model,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user,
                 "images": [ollama_utils.image_to_b64(png_path)]},
            ],
            schema=schemas.OCR_SCHEMA,
            options={"num_predict": 8000, "num_ctx": 16384},  # 4000 let the
            # VL model's (un-disableable) thinking chain starve the JSON on
            # dense pages: content truncated mid-string
            keep_alive=keep_alive,
            require_keys=("text", "blank_page"),
        )
        data, flags = validate_ocr(raw)
    except (ollama_utils.OllamaError, ValueError) as e:
        return None, [], attempted, str(e)
    return data, flags, attempted, None


def validate_ocr(raw):
    """Normalize + sanity-check model output. Returns (data, flags)."""
    flags = []
    name = str(raw.get("name") or "").strip()
    sid = re.sub(r"\s+", "", str(raw.get("student_id") or ""))
    text = str(raw.get("text") or "").strip()
    blank = bool(raw.get("blank_page"))
    notes = str(raw.get("notes") or "").strip()

    if blank:
        flags.append("blank_page")
    else:
        if not name:
            flags.append("missing_name")
        if not sid:
            flags.append("missing_id")
        elif not ID_RE.fullmatch(sid):
            flags.append("id_format")
        if len(text.split()) < MIN_WORDS:
            flags.append("thin_text")

    return ({"name": name, "student_id": sid, "text": _clean_text(text, sid),
             "blank_page": blank, "notes": notes}, flags)


def _clean_text(text, sid):
    """Tidy the transcript for scoring: drop lines that are only the leaked
    student ID or Chinese name, unwrap handwriting line breaks (keep blank
    lines as paragraph separators)."""
    if not text:
        return text
    kept = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            kept.append("")
            continue
        # CJK-only lines (with optional digits/punctuation) are the handwritten
        # name/ID line, not essay content.
        stripped = re.sub(r"[一-鿿　-〿0-9\s.。,，:：;；·\-—]", "", line)
        if not stripped:
            continue
        if sid and sid in line.replace(" ", ""):
            line = line.replace(sid, " ").strip() or None
            if line is None:
                continue
        kept.append(line)
    text = "\n".join(kept)
    # Single newlines are handwriting wrap; keep double newlines (paragraphs).
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


def _record(stem, page, model, data, flags, attempted, error=None):
    if error is not None:
        return {"pdf": stem, "page": page, "status": "error",
                "attempted": attempted, "model": model,
                "ts": _now(), "data": None, "flags": ["ocr_failed"],
                "review_reasons": [f"ocr_failed: {error[:200]}"]}
    return {"pdf": stem, "page": page,
            "status": "needs_review" if flags else "ok",
            "attempted": attempted, "model": model, "ts": _now(),
            "data": data, "flags": flags, "review_reasons": list(flags)}


def _flag_duplicates(results, results_path):
    """Flag every page whose student_id also appears on another page."""
    by_id = {}
    for (stem, page), rec in results.items():
        sid = (rec.get("data") or {}).get("student_id") or ""
        if sid and rec["status"] != "error":
            by_id.setdefault(sid, []).append((stem, page))
    dupes = {k for k, v in by_id.items() if len(v) > 1}
    n_pages = 0
    for sid in dupes:
        for stem, page in by_id[sid]:
            rec = results[(stem, page)]
            if "duplicate_id" not in rec["flags"]:
                rec["flags"] = rec["flags"] + ["duplicate_id"]
                others = [f"{s} p{p}" for s, p in by_id[sid] if (s, p) != (stem, page)]
                rec["review_reasons"] = rec["review_reasons"] + [
                    f"duplicate_id: also on {', '.join(others)}"]
                rec["status"] = "needs_review"
                store.append(results_path, rec)  # last-write-wins
                n_pages += 1
    return n_pages


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")
