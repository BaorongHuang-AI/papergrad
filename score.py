"""Pass B: LLM scoring per essay -> work/eval_results.jsonl.

Scores are validated in code (Ollama grammars don't enforce ranges):
subscores clamped to their rubric max, error quotes must actually appear in
the transcript, error list capped at 15, duplicate quotes dropped.
"""

import datetime

import ollama_utils
import prompts
import schemas
import store

MAX_ERRORS = 15
# Flags that mean "a teacher should look at this". The others (subscore_clamped,
# score_clamped, dropped_error_quotes, errors_truncated, sentence_dropped,
# sentence_count) describe cleanup the code already did.
REVIEW_FLAGS = {"subscore_invalid", "score_invalid"}
SUBSCORE_MAX = {
    "content": 40,
    "organization": 20,
    "language_accuracy": 25,
    "vocabulary_fluency": 15,
}

# Translation task (--task translation): CET rubric, one 0-15 score in five
# bands. The band label is always computed from the score in code -- the
# model's band judgment is never trusted.
TR_MAX_SCORE = 15
TR_BANDS = ((13, 15, "13-15"), (10, 12, "10-12"), (7, 9, "7-9"),
            (4, 6, "4-6"), (1, 3, "1-3"))
# CET-essay task (--task essay_cet): same numeric bands, official 档名 from
# 四六级作文评分标准速览.docx.
CET_MAX_SCORE = 15
CET_BANDS = TR_BANDS
CET_BAND_NAMES = {"13-15": "冲刺档", "10-12": "良好档", "7-9": "合格档",
                  "4-6": "低分档", "1-3": "极低档", "0": "零分"}
# The translation scorer tends to echo "得分：12" / "Band: 10-12" into the
# prose fields; _clean_prose cuts these too (CET-essay scorer does the same).
TR_PROSE_MARKERS = ("得分", "Band", "band_comment")


def _band_from_score(score, bands=TR_BANDS):
    """Official band label for a clamped 0-15 score."""
    if score <= 0:
        return "0"
    return next(label for lo, hi, label in bands if lo <= score <= hi)


def run_score(ocr_results, results_path, model="qwen3.5:35b-a3b-q4_K_M",
              think=False, redo_failed=False, keep_alive="30m", log=print,
              task="essay", topic=None):
    """Score every OCR result that has text (essay or translation, per
    `task`). `ocr_results` is the dict from store.load(ocr_results.jsonl).
    `topic` (essay_cet only) overrides prompts.CET_TOPIC -- a registry key
    from prompts.CET_TOPICS or literal task text; None = the default topic.
    Returns a summary dict."""
    if task in ("essay", "essay_cet"):
        topic = prompts.resolve_topic(topic, task=task)
    results = store.load(results_path)
    todo = [
        (stem, page, rec)
        for (stem, page), rec in sorted(ocr_results.items())
        if rec["status"] != "error"
        and not (rec.get("data") or {}).get("blank_page")
        and (rec.get("data") or {}).get("text", "").strip()
    ]
    ok = needs = errs = 0
    score_key = "score" if task in ("translation", "essay_cet") else "total"
    for n, (stem, page, ocr_rec) in enumerate(todo, 1):
        prev = results.get((stem, page))
        if prev and _done(prev, redo_failed):
            continue
        data, flags, attempted, error = _score_one(
            stem, page, ocr_rec, model, think, keep_alive, prev, task=task,
            topic=topic)
        rec = _record(stem, page, model, think, data, flags, attempted, error)
        store.append(results_path, rec)
        results[(stem, page)] = rec
        if rec["status"] == "error":
            errs += 1
        elif rec["status"] == "needs_review":
            needs += 1
        else:
            ok += 1
        log(f"[score {n}/{len(todo)}] {stem} p{page}: {rec['status']} "
            f"{score_key}={data[score_key] if data else '-'}"
            + (f" flags={rec['flags']}" if rec["flags"] else ""))
    store.compact(results_path, results)
    return {"processed": ok + needs + errs, "ok": ok, "needs_review": needs,
            "error": errs, "candidates": len(todo)}


def _done(prev, redo_failed):
    if prev["status"] == "ok":
        return True
    if prev["status"] in ("needs_review", "error"):
        return not redo_failed
    return False


def _score_one(stem, page, ocr_rec, model, think, keep_alive, prev, task="essay",
               topic=None):
    attempted = (prev.get("attempted", 0) if prev else 0) + 1
    text = ocr_rec["data"]["text"]
    word_count = len(text.split())
    if task == "translation":
        system = prompts.SCORE_SYSTEM_TR
        user_tmpl = prompts.SCORE_USER_TR
        spec = prompts.SCORE_JSON_SPEC_THINK_TR
        schema = schemas.SCORE_SCHEMA_TRANSLATION
        require_keys = ("sentences", "errors", "score")
        validate = validate_score_translation
    elif task == "essay_cet":
        system = prompts.SCORE_SYSTEM_CET
        user_tmpl = prompts.SCORE_USER_CET
        spec = prompts.SCORE_JSON_SPEC_THINK_CET
        schema = schemas.SCORE_SCHEMA_CET
        require_keys = ("score", "errors")
        validate = validate_score_cet
    else:
        system = prompts.SCORE_SYSTEM
        user_tmpl = prompts.SCORE_USER
        spec = prompts.SCORE_JSON_SPEC_THINK
        schema = schemas.SCORE_SCHEMA
        require_keys = ("subscores", "errors")
        validate = validate_score
    user_prompt = (user_tmpl.replace("__TOPIC__", topic or "")
                            .replace("{word_count}", str(word_count))
                            .replace("{text}", text))
    if think:
        user_prompt += spec
    try:
        raw = ollama_utils.chat_json(
            model,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user_prompt},
            ],
            schema=None if think else schema,
            think=think,
            options={"num_predict": 4000, "num_ctx": 16384},
            keep_alive=keep_alive,
            require_keys=require_keys,
        )
        data, flags = validate(raw, text, word_count)
    except (ollama_utils.OllamaError, ValueError) as e:
        return None, [], attempted, str(e)
    return data, flags, attempted, None


def locate_quote(text, quote):
    """(start, end) span of `quote` inside `text`, or None. Uses the same
    tolerant matching as _validate_errors: whitespace-normalized, then
    case-sensitive, then case-insensitive. Shared by the advice pass and the
    HTML report for inline error marking."""
    q = " ".join((quote or "").split())
    if not q:
        return None
    norm, idx, sp = [], [], True
    for i, ch in enumerate(text):
        if ch.isspace():
            if sp:
                continue
            norm.append(" ")
            idx.append(i)
            sp = True
        else:
            norm.append(ch)
            idx.append(i)
            sp = False
    if norm and norm[-1] == " ":
        norm.pop()
        idx.pop()
    norm_s = "".join(norm)
    at = norm_s.find(q)
    if at < 0:
        low, ql = norm_s.casefold(), q.casefold()
        if len(low) != len(norm_s):  # unicode casefold changed length; bail out
            low, ql = norm_s.lower(), q.lower()
        at = low.find(ql)
    if at < 0:
        return None
    return idx[at], idx[at + len(q) - 1] + 1


def validate_score(raw, transcript, word_count):
    flags = []
    subs_in = raw.get("subscores") or {}
    subs = {}
    for key, mx in SUBSCORE_MAX.items():
        try:
            v = int(subs_in.get(key))
            if not 0 <= v <= mx:
                v = max(0, min(mx, v))
                flags.append("subscore_clamped")
        except (TypeError, ValueError):
            v = 0
            flags.append("subscore_invalid")
        subs[key] = v

    errors, n_dropped, n_truncated = _validate_errors(
        raw.get("errors") or [], transcript)
    if n_dropped:
        flags.append("dropped_error_quotes")
    if n_truncated:
        flags.append("errors_truncated")

    data = {
        "subscores": subs,
        "total": sum(subs.values()),
        "errors": errors,
        "strengths_zh": _clean_prose(str(raw.get("strengths_zh") or "")),
        "overall_comment_zh": _clean_prose(str(raw.get("overall_comment_zh") or "")),
        "word_count": word_count,
    }
    return data, flags


def validate_score_translation(raw, transcript, word_count):
    """Validate a CET translation score: integer 0-15 (clamped in code; the
    band label is always computed from the score), one verdict row per
    source sentence, and the same verbatim-quote error validation as
    essays (translation error types)."""
    flags = []
    try:
        score = int(raw.get("score"))
        if not 0 <= score <= TR_MAX_SCORE:
            score = max(0, min(TR_MAX_SCORE, score))
            flags.append("score_clamped")
    except (TypeError, ValueError):
        score = 0
        flags.append("score_invalid")

    sentences, n_dropped = _validate_sentences(raw.get("sentences") or [])
    if n_dropped:
        flags.append("sentence_dropped")
    if len(sentences) != len(prompts.TR_SOURCE_ZH):
        flags.append("sentence_count")

    errors, n_dropped, n_truncated = _validate_errors(
        raw.get("errors") or [], transcript, types=schemas.TR_ERROR_TYPES)
    if n_dropped:
        flags.append("dropped_error_quotes")
    if n_truncated:
        flags.append("errors_truncated")

    def clean(field):
        return _clean_prose(str(raw.get(field) or ""), TR_PROSE_MARKERS)

    data = {
        "task": "translation",
        "score": score,
        "band": _band_from_score(score),
        "band_comment_zh": clean("band_comment_zh"),
        "sentences": sentences,
        "errors": errors,
        "strengths_zh": clean("strengths_zh"),
        "overall_comment_zh": clean("overall_comment_zh"),
        "word_count": word_count,
    }
    return data, flags


def validate_score_cet(raw, transcript, word_count):
    """Validate a CET-essay score: integer 0-15 (clamped; band label always
    computed in code), three Chinese dimension assessments, deduction rows
    (enum + integer points), and essay-type verbatim-quote error validation."""
    flags = []
    try:
        score = int(raw.get("score"))
        if not 0 <= score <= CET_MAX_SCORE:
            score = max(0, min(CET_MAX_SCORE, score))
            flags.append("score_clamped")
    except (TypeError, ValueError):
        score = 0
        flags.append("score_invalid")

    deductions = []
    for d in raw.get("deductions") or []:
        dtype = d.get("type")
        note = str(d.get("note_zh") or "").strip()
        try:
            points = int(d.get("points"))
            if not 0 < points <= 9:
                points = max(1, min(9, points))
        except (TypeError, ValueError):
            points = 1
        if dtype in schemas.CET_DEDUCTION_TYPES and note:
            deductions.append({"type": dtype, "points": points,
                               "note_zh": note})

    errors, n_dropped, n_truncated = _validate_errors(
        raw.get("errors") or [], transcript)
    if n_dropped:
        flags.append("dropped_error_quotes")
    if n_truncated:
        flags.append("errors_truncated")

    def clean(field):
        return _clean_prose(str(raw.get(field) or ""), TR_PROSE_MARKERS)

    band = _band_from_score(score, CET_BANDS)
    data = {
        "task": "essay_cet",
        "score": score,
        "band": band,
        "band_zh": CET_BAND_NAMES.get(band, band),
        "band_comment_zh": clean("band_comment_zh"),
        "dimensions": {"content_zh": clean("content_zh"),
                       "language_zh": clean("language_zh"),
                       "structure_zh": clean("structure_zh")},
        "deductions": deductions,
        "errors": errors,
        "strengths_zh": clean("strengths_zh"),
        "overall_comment_zh": clean("overall_comment_zh"),
        "word_count": word_count,
    }
    return data, flags


def _validate_sentences(rows):
    """Keep one verdict row per source-sentence index (1..N), with a valid
    verdict and a non-empty comment; dedupe by idx (first wins), sorted."""
    n_src = len(prompts.TR_SOURCE_ZH)
    by_idx = {}
    dropped = 0
    for row in rows:
        try:
            idx = int(row.get("idx"))
        except (TypeError, ValueError):
            dropped += 1
            continue
        verdict = row.get("verdict")
        comment = str(row.get("comment_zh") or "").strip()
        if (not 1 <= idx <= n_src or verdict not in schemas.TR_VERDICTS
                or not comment or idx in by_idx):
            dropped += 1
            continue
        by_idx[idx] = {"idx": idx, "verdict": verdict, "comment_zh": comment}
    return [by_idx[i] for i in sorted(by_idx)], dropped


def _validate_errors(errors, transcript, types=schemas.ERROR_TYPES):
    norm_t = " ".join(transcript.split())
    norm_t_low = norm_t.casefold()
    seen = set()
    kept = []
    dropped = truncated = 0
    for e in errors:
        orig = str(e.get("original") or "").strip()
        corrected = str(e.get("corrected") or "").strip()
        explanation = str(e.get("explanation_zh") or "").strip()
        etype = e.get("type")
        if (not orig or not corrected or not explanation
                or etype not in types):
            dropped += 1
            continue
        key = orig.casefold()
        if key in seen:
            dropped += 1
            continue
        norm_o = " ".join(orig.split())
        if norm_o in norm_t or norm_o.casefold() in norm_t_low:
            if len(kept) >= MAX_ERRORS:
                truncated += 1
                continue
            seen.add(key)
            kept.append({"type": etype, "original": orig,
                         "corrected": corrected, "explanation_zh": explanation})
        else:
            dropped += 1
    return kept, dropped, truncated


def _clean_prose(text, extra_markers=()):
    """The scorer sometimes appends the overall comment or a score echo
    ("overall_comment_zh：…", "Score: Content 24, …") to the strengths field;
    keep only the field's own prose. Translation prompts additionally echo
    "得分：…" / "Band: …" (extra_markers)."""
    markers = ("overall_comment", "overall comment", "Score:", "总评", "总分") \
        + tuple(extra_markers)
    for marker in markers:
        i = text.find(marker)
        if i > 0:
            text = text[:i]
    return text.strip()


def _record(stem, page, model, think, data, flags, attempted, error=None):
    if error is not None:
        return {"pdf": stem, "page": page, "status": "error",
                "attempted": attempted, "model": model, "think": think,
                "ts": _now(), "data": None, "flags": ["score_failed"],
                "review_reasons": [f"score_failed: {error[:200]}"]}
    review = [f for f in flags if f in REVIEW_FLAGS]
    return {"pdf": stem, "page": page,
            "status": "needs_review" if review else "ok",
            "attempted": attempted, "model": model, "think": think,
            "ts": _now(), "data": data, "flags": flags,
            "review_reasons": review}


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")
