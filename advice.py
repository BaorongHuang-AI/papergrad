"""Pass C: per-student practice plan -> work/advice_results.jsonl.

Builds on the validated scoring results (never re-derives errors): the top 3
things this student should practice, plus 4-6 exercises grounded in their own
sentences. Code-side validation mirrors score.py: exactly 3 focus points,
kind enum, dedupe, cap of 8 exercises, "rewrite" items must quote the
transcript verbatim (same tolerant matcher).
"""

import datetime
from collections import Counter

import ollama_utils
import prompts
import schemas
import store
from score import locate_quote

MAX_EXERCISES = 8
KIND_LABEL = {"rewrite": "改写句子", "fill": "填空", "choice": "选择题"}


def run_advice(ocr_results, eval_results, results_path,
               model="qwen3.5:35b-a3b-q4_K_M", redo_failed=False,
               keep_alive="30m", log=print, task="essay"):
    """Advise every essay/translation that was scored. `ocr_results`/
    `eval_results` are dicts from store.load. Returns a summary dict."""
    results = store.load(results_path)
    todo = [
        (stem, page, rec, eval_results[(stem, page)])
        for (stem, page), rec in sorted(ocr_results.items())
        if rec["status"] != "error"
        and (rec.get("data") or {}).get("text", "").strip()
        and (eval_results.get((stem, page)) or {}).get("data")
        and eval_results[(stem, page)]["status"] != "error"
    ]
    ok = needs = errs = 0
    for n, (stem, page, ocr_rec, eval_rec) in enumerate(todo, 1):
        prev = results.get((stem, page))
        if prev and _done(prev, redo_failed):
            continue
        data, flags, attempted, error = _advice_one(
            stem, page, ocr_rec, eval_rec, model, keep_alive, prev, task=task)
        rec = _record(stem, page, model, data, flags, attempted, error)
        store.append(results_path, rec)
        results[(stem, page)] = rec
        if rec["status"] == "error":
            errs += 1
        elif rec["status"] == "needs_review":
            needs += 1
        else:
            ok += 1
        log(f"[advice {n}/{len(todo)}] {stem} p{page}: {rec['status']} "
            f"focus={len(data['focus']) if data else '-'} "
            f"exercises={len(data['exercises']) if data else '-'}"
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


def _subscores_digest(d, task="essay"):
    if task == "translation":
        c = Counter(s.get("verdict") for s in d.get("sentences", []))
        return (f"CET translation score {d.get('score', 0)}/15 "
                f"(band {d.get('band', '?')}); source sentences: "
                f"{c.get('good', 0)} good, {c.get('minor', 0)} minor, "
                f"{c.get('major', 0)} major, {c.get('omitted', 0)} omitted")
    if task == "essay_cet":
        dims = d.get("dimensions", {})
        ded = "; ".join(f"{x['type']} -{x['points']} ({x['note_zh']})"
                        for x in d.get("deductions", [])) or "none"
        return (f"CET essay score {d.get('score', 0)}/15 "
                f"(band {d.get('band', '?')} {d.get('band_zh', '')}); "
                f"dimensions: 内容 {dims.get('content_zh', '')} / "
                f"语言 {dims.get('language_zh', '')} / "
                f"结构 {dims.get('structure_zh', '')}; deductions: {ded}")
    s = d.get("subscores", {})
    return (f"Content {s.get('content', 0)}/40, Organization {s.get('organization', 0)}/20, "
            f"Language accuracy {s.get('language_accuracy', 0)}/25, "
            f"Vocabulary & fluency {s.get('vocabulary_fluency', 0)}/15, "
            f"TOTAL {d.get('total', 0)}/100")


def _errors_digest(errors):
    if not errors:
        return "(no errors recorded -- judge from the transcript and scores)"
    return "\n".join(
        f'- {e["type"]}: "{e["original"]}" -> "{e["corrected"]}" | {e["explanation_zh"]}'
        for e in errors)


def _advice_one(stem, page, ocr_rec, eval_rec, model, keep_alive, prev,
                task="essay"):
    attempted = (prev.get("attempted", 0) if prev else 0) + 1
    text = ocr_rec["data"]["text"]
    evd = eval_rec["data"]
    if task == "translation":
        system, user_tmpl = prompts.ADVICE_SYSTEM_TR, prompts.ADVICE_USER_TR
    elif task == "essay_cet":
        system, user_tmpl = prompts.ADVICE_SYSTEM_CET, prompts.ADVICE_USER_CET
    else:
        system, user_tmpl = prompts.ADVICE_SYSTEM, prompts.ADVICE_USER
    user_prompt = (
        user_tmpl
        .replace("{word_count}", str(evd.get("word_count", len(text.split()))))
        .replace("{subscores}", _subscores_digest(evd, task))
        .replace("{errors}", _errors_digest(evd.get("errors", [])))
        .replace("{text}", text)
    )
    try:
        raw = ollama_utils.chat_json(
            model,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user_prompt},
            ],
            schema=schemas.ADVICE_SCHEMA,
            options={"num_predict": 3000, "num_ctx": 16384},
            keep_alive=keep_alive,
            require_keys=("focus_zh", "exercises"),
        )
        data, flags = validate_advice(raw, text)
    except (ollama_utils.OllamaError, ValueError) as e:
        return None, [], attempted, str(e)
    return data, flags, attempted, None


def validate_advice(raw, transcript):
    flags = []
    focus = []
    raw_focus = raw.get("focus_zh") or []
    for f in raw_focus[:3]:
        point = str(f.get("point_zh") or "").strip()
        reason = str(f.get("reason_zh") or "").strip()
        if point and reason:
            focus.append({"point_zh": point, "reason_zh": reason})
    if len(focus) != 3 or len(raw_focus) != 3:
        flags.append("focus_count")

    seen, exercises, dropped_rewrite = set(), [], 0
    for ex in raw.get("exercises") or []:
        kind = ex.get("kind")
        item = str(ex.get("item") or "").strip()
        answer = str(ex.get("answer") or "").strip()
        hint = str(ex.get("hint_zh") or "").strip()
        if kind not in schemas.EXERCISE_KINDS or not item or not answer:
            continue
        key = item.casefold()
        if key in seen:
            continue
        if kind == "rewrite" and locate_quote(transcript, item) is None:
            dropped_rewrite += 1
            continue
        try:
            target = int(ex.get("target"))
            if not 1 <= target <= 3:
                target = None
        except (TypeError, ValueError):
            target = None
        seen.add(key)
        exercises.append({"kind": kind, "item": item, "answer": answer,
                          "hint_zh": hint, "target": target})
        if len(exercises) >= MAX_EXERCISES:
            break
    if dropped_rewrite:
        flags.append("dropped_rewrite_quote")

    return {"focus": focus, "exercises": exercises}, flags


def _record(stem, page, model, data, flags, attempted, error=None):
    if error is not None:
        return {"pdf": stem, "page": page, "status": "error",
                "attempted": attempted, "model": model,
                "ts": _now(), "data": None, "flags": ["advice_failed"],
                "review_reasons": [f"advice_failed: {error[:200]}"]}
    # Advice is supplementary: only an unusable plan (no focus points) needs
    # a teacher's attention; everything else is informational.
    review = ["no_focus"] if not data["focus"] else []
    return {"pdf": stem, "page": page,
            "status": "needs_review" if review else "ok",
            "attempted": attempted, "model": model,
            "ts": _now(), "data": data, "flags": flags,
            "review_reasons": review}


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")
