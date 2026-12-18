"""Score/advise/report ONE class's pages from the shared batch store.

The score and advice stages have no --pages filter (they process every
eligible record in the stage's input JSONL), so running `run.py --stage all`
after a multi-class OCR would score all classes at once. This driver filters
the OCR store down to the PDFs matched by --pdfs (e.g.
"scans/class6/*-writing.pdf"), then runs score -> advice -> report -> html on
just those pages against the SAME workdir stores (records are keyed
(pdf_stem, page), so classes never contaminate each other). Rebuild the final
merged reports afterwards with `run.py --stage report --task <task>`.

Unloads the OCR model before scoring (never both models in VRAM).
"""

import argparse
import sys
from pathlib import Path

import advice
import htmlreport
import ocr
import ollama_utils
import report
import run
import score
import store

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdfs", nargs="+", required=True,
                    help="glob(s) for ONE class's writing PDFs")
    ap.add_argument("--task", default="essay_cet",
                    choices=["essay", "translation", "essay_cet"])
    ap.add_argument("--workdir", default="work")
    ap.add_argument("--outdir", default="reports")
    ap.add_argument("--ocr-model", default="qwen2.5vl:7b")
    ap.add_argument("--scorer-model", default="qwen3.5:35b-a3b-q4_K_M")
    ap.add_argument("--redo-failed", action="store_true")
    ap.add_argument("--topic", default=None,
                    help="essay/essay_cet writing task: a prompts.CET_TOPICS "
                         "registry key or literal task text")
    args = ap.parse_args()

    pdfs = run.expand_pdfs(args.pdfs)
    if not pdfs:
        sys.exit(f"no PDFs matched: {args.pdfs}")
    stems = {p.stem for p in pdfs}

    workdir = Path(args.workdir)
    ocr_path = workdir / "ocr_results.jsonl"
    eval_path = workdir / "eval_results.jsonl"
    advice_path = workdir / "advice_results.jsonl"

    ocr_all = store.load(ocr_path)
    subset = {k: v for k, v in ocr_all.items() if k[0] in stems}
    print(f"[class] {len(pdfs)} pdf(s), {len(subset)} OCR pages in store "
          f"(store total {len(ocr_all)})")
    if not subset:
        sys.exit("no OCR records for these PDFs -- run the ocr stage first")

    log = run.ETALog()
    if args.ocr_model in ollama_utils.loaded_models():
        log(f"[class] unloading {args.ocr_model} to free VRAM...")
        ollama_utils.unload(args.ocr_model)

    summary = score.run_score(subset, eval_path, model=args.scorer_model,
                              redo_failed=args.redo_failed, log=log,
                              task=args.task, topic=args.topic)
    log(f"[score] done: {summary}")

    eval_subset = {k: v for k, v in store.load(eval_path).items()
                   if k[0] in stems}
    summary = advice.run_advice(subset, eval_subset, advice_path,
                                model=args.scorer_model,
                                redo_failed=args.redo_failed, log=log,
                                task=args.task)
    log(f"[advice] done: {summary}")

    advice_subset = ({k: v for k, v in store.load(advice_path).items()
                      if k[0] in stems} if advice_path.exists() else {})
    summary = report.build_reports(subset, eval_subset, args.outdir, log=log,
                                   task=args.task)
    log(f"[report] wrote {args.outdir}/: {summary}")
    summary = htmlreport.build_html(subset, eval_subset, args.outdir,
                                    advice_results=advice_subset, log=log,
                                    task=args.task)
    log(f"[report] wrote {args.outdir}/html/: {summary}")


if __name__ == "__main__":
    main()
