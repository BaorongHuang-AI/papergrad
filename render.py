"""Render scanned PDF pages to PNG cache: work/png/{pdf_stem}/p{NNN}.png."""

from pathlib import Path

import pypdfium2 as pdfium


def render_pdfs(pdf_paths, png_root, scale=2.0, pages=None, limit=None, log=print):
    """Render selected pages of each PDF into the PNG cache.

    pages: set of 1-based page numbers, or None for all.
    limit: if set (and pages is None), only the first `limit` pages per PDF.
    Returns the job list [(pdf_stem, page_no, png_path), ...] for the selection.
    Existing PNGs are reused (delete work/png to re-render at a new --scale).
    """
    jobs = []
    for pdf_path in pdf_paths:
        pdf_path = Path(pdf_path)
        out_dir = Path(png_root) / pdf_path.stem
        out_dir.mkdir(parents=True, exist_ok=True)
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            n_pages = len(doc)
            selected = _select_pages(n_pages, pages, limit)
            n_new = 0
            for page_no in selected:
                png_path = out_dir / f"p{page_no:03d}.png"
                if not png_path.exists():
                    doc[page_no - 1].render(scale=scale).to_pil().save(png_path)
                    n_new += 1
                jobs.append((pdf_path.stem, page_no, png_path))
            log(f"[render] {pdf_path.name}: {len(selected)}/{n_pages} pages "
                f"({n_new} newly rendered)")
        finally:
            doc.close()
    return jobs


def png_job(png_root, pdf_stem, page_no):
    return Path(png_root) / pdf_stem / f"p{page_no:03d}.png"


def _select_pages(n_pages, pages, limit):
    if pages is not None:
        return [p for p in sorted(pages) if 1 <= p <= n_pages]
    if limit is not None:
        return list(range(1, min(limit, n_pages) + 1))
    return list(range(1, n_pages + 1))
