"""Independent local re-read of student IDs before email matching.

Renders every scored page at scale 3.0 (fresh cache <workdir>/png3/) and asks
the local vision model to read the handwritten ID digit-by-digit with a
focused prompt, plus every other digit string on the page (birthdays, seat
numbers). Second opinion on <workdir>/ocr_results.jsonl IDs -- guards against
OCR misreads before anything is matched to email addresses (a wrong send is
irreversible). 100% local. Output: <workdir>/id_verify.jsonl keyed
(pdf_stem, page):
  data: {vl_name, vl_id, other_numbers[], id_location}
Resumable; rerun to fill error records. Per batch, pass e.g.
--workdir work_w3 --pdf-dir scans_w3.
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

import ollama_utils
import render
import schemas
import store

VL_MODEL = "qwen3-vl:8b"
SCALE = 3.0

VERIFY_SYSTEM = (
    "You are a meticulous transcriber of handwritten digits on scanned "
    "documents. You report only digits that are visibly written on the page "
    "and never invent or complete numbers."
)

VERIFY_USER = (
    "This scan is one student's handwritten page (an English essay or a "
    "Chinese-to-English translation). Somewhere on the page (next to the "
    "Chinese name, in a corner, or in the margin) the student handwrote their "
    "student ID number -- a 10-digit number, but one or "
    "two digits are sometimes missing or unclear.\n\n"
    "TASK: find the student ID and read it DIGIT BY DIGIT. Distinguish 0 and 6 "
    "carefully at every position. Report exactly the digits that are visible; "
    "if only 8 or 9 digits are written, report 8 or 9 -- do NOT pad to 10.\n\n"
    "Also report every OTHER digit string visible anywhere on the page "
    "(birthday, seat number, page number, date) in other_numbers. If the page "
    "has no ID-like number, leave id_read empty."
)

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string",
                 "description": "handwritten Chinese name, '' if absent"},
        "id_read": {"type": "string",
                    "description": "the student ID digits, '' if none found"},
        "id_location": {"type": "string",
                        "description": "where on the page, e.g. 'top-left'"},
        "other_numbers": {
            "type": "array", "items": {"type": "string"},
            "description": "other digit strings on the page"},
    },
    "required": ["name", "id_read", "other_numbers"],
}


def digits(s):
    return re.sub(r"\D", "", str(s or ""))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    global VL_MODEL
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default="work",
                    help="batch workdir holding ocr/eval results (default work)")
    ap.add_argument("--pdf-dir", default="scans",
                    help="directory with the source PDFs (comma-separated "
                         "list OK when the batch spans several folders)")
    ap.add_argument("--model", default=VL_MODEL,
                    help="vision model for the re-read (qwen2.5vl:7b = no "
                         "thinking channel, roster-verified identity reader)")
    args = ap.parse_args()
    VL_MODEL = args.model
    workdir = Path(args.workdir)
    png3 = workdir / "png3"
    out_path = workdir / "id_verify.jsonl"

    ocr_results = store.load(workdir / "ocr_results.jsonl")
    eval_results = store.load(workdir / "eval_results.jsonl")
    results = store.load(out_path) if out_path.exists() else {}

    # Sweep every scored page (a feedback email exists for it).
    todo = [(stem, page) for (stem, page), rec in sorted(ocr_results.items())
            if (eval_results.get((stem, page)) or {}).get("data")]
    pdfs = {}
    for d in args.pdf_dir.split(","):
        d = d.strip()
        if d:
            pdfs.update({p.stem: p for p in Path(d).glob("*.pdf")})

    log = _ETALog()
    ok = errs = 0
    for n, (stem, page) in enumerate(todo, 1):
        prev = results.get((stem, page))
        if prev and prev.get("status") != "error":
            continue
        attempted = (prev.get("attempted", 0) if prev else 0) + 1
        png = render.png_job(png3, stem, page)
        if not png.exists():
            render.render_pdfs([pdfs[stem]], png3, scale=SCALE,
                               pages={page}, log=lambda m: None)
        try:
            raw = ollama_utils.chat_json(
                VL_MODEL,
                [
                    {"role": "system", "content": VERIFY_SYSTEM},
                    {"role": "user", "content": VERIFY_USER,
                     "images": [ollama_utils.image_to_b64(png)]},
                ],
                schema=VERIFY_SCHEMA,
                options={"num_predict": 600, "num_ctx": 16384},
                keep_alive="30m",
                require_keys=("id_read", "other_numbers"),
            )
            data = {
                "vl_name": str(raw.get("name") or "").strip(),
                "vl_id": digits(raw.get("id_read")),
                "id_location": str(raw.get("id_location") or "").strip(),
                "other_numbers": [digits(x) for x in
                                  (raw.get("other_numbers") or []) if digits(x)],
            }
            rec = {"pdf": stem, "page": page, "status": "ok",
                   "attempted": attempted, "model": VL_MODEL,
                   "ts": _now(), "data": data, "flags": [], "review_reasons": []}
            ok += 1
        except (ollama_utils.OllamaError, ValueError, KeyError) as e:
            rec = {"pdf": stem, "page": page, "status": "error",
                   "attempted": attempted, "model": VL_MODEL,
                   "ts": _now(), "data": None, "flags": ["vl_failed"],
                   "review_reasons": [f"vl_failed: {str(e)[:200]}"]}
            errs += 1
        store.append(out_path, rec)
        results[(stem, page)] = rec
        d = rec.get("data") or {}
        ocr_id = (ocr_results[(stem, page)].get("data") or {}).get("student_id", "")
        log(f"[idv {n}/{len(todo)}] {stem} p{page}: "
            f"vl={d.get('vl_id', '-')} ocr={ocr_id} "
            f"{'agree' if d.get('vl_id') == ocr_id else rec['status']}")
    store.compact(out_path, results)
    ollama_utils.unload(VL_MODEL)
    print(f"[idv] done: {ok} ok, {errs} errors -> {out_path}")


class _ETALog:
    def __init__(self):
        import time
        self.t = time.time
        self.last = None

    def __call__(self, msg):
        import re as _re
        m = _re.match(r"\[(\w+)\s+(\d+)/(\d+)\]", msg)
        if m:
            now = self.t()
            if self.last:
                left = (now - self.last) * (int(m.group(3)) - int(m.group(2)))
                msg += f"  [{left / 60:.0f}m left]"
            self.last = now
        print(msg, flush=True)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


if __name__ == "__main__":
    main()
