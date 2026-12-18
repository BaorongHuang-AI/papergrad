"""CLI entry point: render -> OCR (vision model) -> score (text LLM) -> report."""

import argparse
import re
import statistics
import sys
import time
from pathlib import Path

import advice
import htmlreport
import ocr
import ollama_utils
import render
import report
import score
import store


class ETALog:
    """Prints log lines, appending a rolling ETA to per-item progress lines
    like "[ocr 12/54] ..." (based on the median of recent item durations)."""

    def __init__(self, log=print):
        self._log = log
        self._deltas = []
        self._last = None

    def __call__(self, msg):
        m = re.match(r"\[(\w+)\s+(\d+)/(\d+)\]", msg)
        if m:
            now = time.time()
            if self._last is not None:
                self._deltas.append(now - self._last)
                if len(self._deltas) >= 2:
                    recent = self._deltas[1:][-10:]  # drop first delta (model load)
                    remaining = statistics.median(recent) * (
                        int(m.group(3)) - int(m.group(2)))
                    msg += f"  [{_fmt_duration(remaining)} left]"
            self._last = now
        self._log(msg)


def _fmt_duration(seconds):
    seconds = int(seconds)  # float math above; 'd' format codes need ints
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


def parse_pages(spec):
    """'1,2,54-56' -> {1, 2, 54, 55, 56}, or None for all pages."""
    pages = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.update(range(int(a), int(b) + 1))
        else:
            pages.add(int(part))
    return pages or None


def expand_pdfs(patterns):
    paths = []
    for pattern in patterns:
        if any(ch in pattern for ch in "*?["):
            paths.extend(sorted(Path(".").glob(pattern)))
        elif Path(pattern).exists():
            paths.append(Path(pattern))
    return paths


def main():
    try:  # cp936 console chokes on printed Chinese names
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        description="OCR + auto-score scanned student work (essays or CET "
                    "translations) via local Ollama.")
    parser.add_argument("--stage", default="all",
                        choices=["render", "ocr", "score", "advice", "report",
                                 "all"])
    parser.add_argument("--task", default="essay",
                        choices=["essay", "translation", "essay_cet"],
                        help="essay = rubric subscores /100; translation = "
                             "CET 0-15 score with per-sentence verdicts; "
                             "essay_cet = CET 0-15 global-scoring rubric")
    parser.add_argument("--pdfs", nargs="+", default=["scans/*.pdf"],
                        help="PDF files and/or glob patterns (default: scans/*.pdf)")
    parser.add_argument("--pages", default=None,
                        help="1-based page selection per PDF, e.g. '1,2,54' or '1-5'")
    parser.add_argument("--limit", type=int, default=None,
                        help="first N pages per PDF (ignored if --pages given)")
    parser.add_argument("--ocr-model", default="qwen3-vl:8b")
    parser.add_argument("--scorer-model", default="qwen3.5:35b-a3b-q4_K_M")
    parser.add_argument("--scale", type=float, default=2.0,
                        help="PDF render scale; raise to 3.0 if OCR is poor")
    parser.add_argument("--think", action="store_true",
                        help="scorer thinking mode (lenient-JSON output path)")
    parser.add_argument("--topic", default=None,
                        help="essay/essay_cet writing task: a prompts.CET_TOPICS "
                             "registry key or literal task text "
                             "(default: prompts.CET_TOPIC / ESSAY_TOPIC)")
    parser.add_argument("--outdir", default="reports")
    parser.add_argument("--workdir", default="work")
    parser.add_argument("--redo-failed", action="store_true",
                        help="rerun needs_review/error items")
    parser.add_argument("--keep-alive", default="30m")
    args = parser.parse_args()

    pdfs = expand_pdfs(args.pdfs)
    if not pdfs:
        sys.exit(f"no PDFs matched: {args.pdfs}")
    log = ETALog()

    workdir = Path(args.workdir)
    workdir.mkdir(exist_ok=True)
    png_root = workdir / "png"
    ocr_path = workdir / "ocr_results.jsonl"
    eval_path = workdir / "eval_results.jsonl"
    advice_path = workdir / "advice_results.jsonl"
    pages = parse_pages(args.pages) if args.pages else None

    jobs = []
    if args.stage in ("render", "ocr", "all"):
        jobs = render.render_pdfs(pdfs, png_root, scale=args.scale,
                                  pages=pages, limit=args.limit, log=log)

    if args.stage in ("ocr", "all"):
        summary = ocr.run_ocr(jobs, ocr_path, model=args.ocr_model,
                              redo_failed=args.redo_failed,
                              keep_alive=args.keep_alive, log=log,
                              task=args.task)
        log(f"[ocr] done: {summary}")

    if args.stage in ("score", "all"):
        ocr_results = store.load(ocr_path)
        if not ocr_results:
            sys.exit("no OCR results -- run `python run.py --stage ocr` first")
        if args.ocr_model in ollama_utils.loaded_models():
            log(f"[score] unloading {args.ocr_model} to free VRAM...")
            ollama_utils.unload(args.ocr_model)
        summary = score.run_score(ocr_results, eval_path,
                                  model=args.scorer_model, think=args.think,
                                  redo_failed=args.redo_failed,
                                  keep_alive=args.keep_alive, log=log,
                                  task=args.task, topic=args.topic)
        log(f"[score] done: {summary}")

    if args.stage in ("advice", "all"):
        ocr_results = store.load(ocr_path)
        eval_results = store.load(eval_path)
        if not eval_results:
            sys.exit("no scoring results -- run `python run.py --stage score` first")
        if args.ocr_model in ollama_utils.loaded_models():
            log(f"[advice] unloading {args.ocr_model} to free VRAM...")
            ollama_utils.unload(args.ocr_model)
        summary = advice.run_advice(ocr_results, eval_results, advice_path,
                                    model=args.scorer_model,
                                    redo_failed=args.redo_failed,
                                    keep_alive=args.keep_alive, log=log,
                                    task=args.task)
        log(f"[advice] done: {summary}")

    if args.stage in ("report", "all"):
        ocr_results = store.load(ocr_path)
        eval_results = store.load(eval_path)
        advice_results = (store.load(advice_path)
                          if advice_path.exists() else {})
        if not ocr_results:
            sys.exit("no OCR results -- run `python run.py --stage ocr` first")
        summary = report.build_reports(ocr_results, eval_results,
                                       args.outdir, log=log, task=args.task)
        log(f"[report] wrote {args.outdir}/: {summary}")
        summary = htmlreport.build_html(ocr_results, eval_results,
                                        args.outdir,
                                        advice_results=advice_results, log=log,
                                        task=args.task)
        log(f"[report] wrote {args.outdir}/html/: {summary}")


if __name__ == "__main__":
    main()
