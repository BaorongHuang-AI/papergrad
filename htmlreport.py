"""Grammarly-style per-student HTML feedback pages + index (reports/html/).

Each scored essay gets {pdf}_p{page}.html: essay text with validated error
quotes underlined inline (click a mark for the correction card), subscore
bars, Chinese strengths + improvement comment, and the full error list.
index.html lists every student (sortable, searchable).

Pages inline all CSS/JS and load nothing external -- they contain student
PII and must never reference any remote resource.
"""

import datetime
import html
import json
import statistics
from collections import Counter
from pathlib import Path

import prompts
from score import CET_BAND_NAMES, CET_BANDS, locate_quote, TR_BANDS

TYPE_LABEL = {
    "grammar": "语法", "spelling": "拼写", "word_choice": "用词",
    "fluency": "流畅度", "punctuation": "标点", "capitalization": "大小写",
}
# Underline color families (Grammarly-style): correctness=red, clarity=blue,
# engagement=purple.
TYPE_FAMILY = {
    "grammar": "correct", "spelling": "correct", "punctuation": "correct",
    "capitalization": "correct", "word_choice": "clarity", "fluency": "engage",
}
BAR_DEFS = [
    ("内容 Content", "content", 40),
    ("结构 Organization", "organization", 20),
    ("语言准确性 Language", "language_accuracy", 25),
    ("词汇与流畅 Vocab & Fluency", "vocabulary_fluency", 15),
]

# Translation task (--task translation): mistranslation joins the red
# correctness family; omission (dropped source content) shares the purple
# family with fluency. VERDICT_LABEL drives the per-sentence chips.
TYPE_LABEL_TR = {
    "grammar": "语法", "spelling": "拼写", "word_choice": "用词",
    "fluency": "流畅度", "punctuation": "标点", "capitalization": "大小写",
    "mistranslation": "误译", "omission": "漏译",
}
TYPE_FAMILY_TR = {
    "grammar": "correct", "spelling": "correct", "punctuation": "correct",
    "capitalization": "correct", "mistranslation": "correct",
    "word_choice": "clarity", "omission": "engage", "fluency": "engage",
}
VERDICT_LABEL = {"good": "良好", "minor": "小错", "major": "严重错误",
                 "omitted": "未译"}


def _esc(s):
    return html.escape(str(s), quote=True)


def _fill(tmpl, **kw):
    """Expand __KEY__ placeholders (templates contain CSS/JS braces, so
    str.format is unusable)."""
    for k, v in kw.items():
        tmpl = tmpl.replace(f"__{k.upper()}__", str(v))
    return tmpl


def build_html(ocr_results, eval_results, outdir, advice_results=None, log=print,
               task="essay"):
    from match_roster import load_roster
    try:  # display name: roster (by student_id) is authoritative over OCR
        roster_name = {s["sid"]: s["name"] for s in load_roster()}
    except Exception:
        roster_name = {}
    translation = task == "translation"
    labels = TYPE_LABEL_TR if translation else TYPE_LABEL
    families = TYPE_FAMILY_TR if translation else TYPE_FAMILY
    hdir = Path(outdir) / "html"
    hdir.mkdir(parents=True, exist_ok=True)
    rows, n_pages, n_err, n_loc, n_adv = [], 0, 0, 0, 0
    for (stem, page), ocr_rec in sorted(ocr_results.items()):
        od = ocr_rec.get("data") or {}
        rname = roster_name.get(od.get("student_id", ""))
        if rname:
            od = {**od, "name": rname}
        eval_rec = eval_results.get((stem, page))
        ev = (eval_rec or {}).get("data") or {}
        adv_rec = (advice_results or {}).get((stem, page))
        adv = (adv_rec or {}).get("data") or {}
        reasons = []
        for rec in (ocr_rec, eval_rec, adv_rec):
            if rec:
                reasons.extend(rec.get("review_reasons") or [])
        text = od.get("text", "")
        rows.append({
            "stem": stem, "page": page, "name": od.get("name", ""),
            "sid": od.get("student_id", ""), "blank": bool(od.get("blank_page")),
            "words": len(text.split()) if text else 0, "reasons": reasons,
            "subs": ev.get("subscores", {}), "total": ev.get("total"),
            "score": ev.get("score"), "band": ev.get("band"),
            "n_err": len(ev.get("errors", [])),
            "href": f"{stem}_p{page:03d}.html" if ev and text else None,
            "ocr_model": ocr_rec.get("model", ""),
            "scorer_model": (eval_rec or {}).get("model", ""),
        })
        if not (ev and text):
            continue
        errs = ev.get("errors", [])
        located = _locate_all(text, errs, labels)
        (hdir / f"{stem}_p{page:03d}.html").write_text(
            _student_page(stem, page, od, ev, errs, located, reasons,
                          ocr_rec.get("model", ""), (eval_rec or {}).get("model", ""),
                          adv if adv.get("focus") or adv.get("exercises") else None,
                          (adv_rec or {}).get("model", ""),
                          task=task, labels=labels, families=families),
            encoding="utf-8")
        n_pages += 1
        n_err += len(errs)
        n_loc += len({seq for _, _, seq, _, _ in located})
        if adv.get("focus") or adv.get("exercises"):
            n_adv += 1
    (hdir / "index.html").write_text(_index_page(rows, task), encoding="utf-8")
    log(f"[html] wrote {n_pages} student pages + index.html "
        f"({n_loc}/{n_err} errors marked inline, {n_adv} with practice plans)")
    return {"pages": n_pages, "errors_marked": n_loc, "errors_total": n_err,
            "with_advice": n_adv}


# ---------- inline marking ------------------------------------------------

def _locate_all(text, errors, labels=TYPE_LABEL):
    """[(start, end, seq, type, label)] for every error quote found in text."""
    out = []
    for seq, e in enumerate(errors, 1):
        span = locate_quote(text, e["original"])
        if span:
            out.append((span[0], span[1], seq, e["type"],
                        labels.get(e["type"], e["type"])))
    return out


def _marked_html(text, located, families=TYPE_FAMILY):
    """Essay HTML with each located error underlined. Paragraph breaks are
    their own segment boundaries, so an error quoted across two paragraphs
    becomes two marks sharing one data-e (both open the same card)."""
    edges = set()
    for s, e, _, _, _ in located:
        edges.update((s, e))
    i = 0
    while True:
        j = text.find("\n\n", i)
        if j < 0:
            break
        edges.update((j, j + 2))
        i = j + 2
    pts = sorted({0, len(text)} | edges)
    by_seq = {loc[2]: loc for loc in located}
    out = ["<p>"]
    prev_active, span_open = (), False
    for a, b in zip(pts, pts[1:]):
        if b <= a:
            continue
        seg = text[a:b]
        if "\n" in seg and not seg.strip():
            if span_open:
                out.append("</span>")
                span_open = False
            out.append("</p><p>")
            prev_active = ()
            continue
        active = tuple(sorted(loc[2] for loc in located
                              if loc[0] <= a and loc[1] >= b))
        if active != prev_active:
            if span_open:
                out.append("</span>")
                span_open = False
            if active:
                p = min((by_seq[s] for s in active),
                        key=lambda l: (l[1] - l[0], l[2]))
                out.append(f'<span class="mk f-{families.get(p[3], "correct")}"'
                           f' data-e="{" ".join(map(str, active))}"'
                           f' title="#{p[2]} {p[4]}">')
                span_open = True
            prev_active = active
        out.append(_esc(seg))
    if span_open:
        out.append("</span>")
    out.append("</p>")
    return "".join(out)


# ---------- pages ----------------------------------------------------------

def _tr_score_cards(ev):
    """Score / band / sentence-verdict cards for the translation task,
    replacing the four essay subscore bars (reuses .bar styles)."""
    score = ev.get("score", 0) or 0
    band = ev.get("band", "")
    c = Counter(s.get("verdict") for s in ev.get("sentences", []))
    segs = "".join(
        f'<div class="bseg{" on" if band == lbl else ""}">{lbl}</div>'
        for _, _, lbl in TR_BANDS)
    chips = "".join(
        f'<span class="vchip v-{v}">{VERDICT_LABEL[v]} {c.get(v, 0)}</span>'
        for v in ("good", "minor", "major", "omitted"))
    return (
        f'<div class="bar"><label><span>得分 Score</span><b>{score}</b>/15</label>'
        f'<div class="track"><div class="fill" style="width:{score / 15 * 100:.0f}%"></div></div></div>'
        f'<div class="bar"><label><span>档次 Band</span><b>{band}</b></label>'
        f'<div class="btrack">{segs}</div></div>'
        f'<div class="bar"><label><span>逐句判定 Sentences</span></label>'
        f'<div class="vrow">{chips}</div></div>')


def _cet_score_cards(ev):
    """Score / band / deduction cards for the CET-essay task, replacing the
    four essay subscore bars (reuses .bar styles)."""
    score = ev.get("score", 0) or 0
    band = ev.get("band", "")
    band_zh = ev.get("band_zh", "")
    segs = "".join(
        f'<div class="bseg{" on" if band == lbl else ""}" '
        f'title="{CET_BAND_NAMES.get(lbl, "")}">{lbl}</div>'
        for _, _, lbl in CET_BANDS)
    ded_label = {"word_count": "字数", "spelling": "拼写",
                 "template": "模板", "other": "其他"}
    deds = ev.get("deductions", [])
    if deds:
        chips = "".join(
            f'<span class="dchip">{_esc(ded_label.get(d["type"], d["type"]))}'
            f' −{d["points"]}</span>' for d in deds)
        ded_row = ('<div class="bar"><label><span>扣分 Deductions</span></label>'
                   f'<div class="vrow">{chips}</div></div>')
    else:
        ded_row = ""
    return (
        f'<div class="bar"><label><span>得分 Score</span><b>{score}</b>/15</label>'
        f'<div class="track"><div class="fill" style="width:{score / 15 * 100:.0f}%"></div></div></div>'
        f'<div class="bar"><label><span>档次 Band</span><b>{band}</b> {band_zh}</label>'
        f'<div class="btrack">{segs}</div></div>'
        f'{ded_row}'
        f'<div class="bar"><label><span>档次评语</span></label>'
        f'<p class="bwhy">{_esc(ev.get("band_comment_zh", "") or "—")}</p></div>')


def _cet_dimensions_panel(ev):
    """三维评析 panel: the grader's 内容/语言/结构 assessments with weights."""
    dims = ev.get("dimensions", {})
    items = (("内容 20%", "content_zh"), ("语言 35%", "language_zh"),
             ("结构 40%", "structure_zh"))
    lis = "".join(
        f'<li><div class="sent-head"><span class="vchip v-none">{_esc(w)}</span></div>'
        f'<p class="why">{_esc(dims.get(k, "") or "—")}</p></li>'
        for w, k in items)
    return ('<section class="panel sents"><h2>三维评析</h2>'
            f'<ol class="sentlist">{lis}</ol></section>')


def _sentences_panel(sentences):
    """原文逐句判定 panel: one row per source sentence with its verdict
    chip, the Chinese source, and the grader's one-line comment."""
    by_idx = {s["idx"]: s for s in sentences}
    lis = []
    for i, src in enumerate(prompts.TR_SOURCE_ZH, 1):
        s = by_idx.get(i)
        if s:
            chip = (f'<span class="vchip v-{_esc(s["verdict"])}">'
                    f'{VERDICT_LABEL.get(s["verdict"], s["verdict"])}</span>')
            comment = _esc(s["comment_zh"])
        else:
            chip = '<span class="vchip v-none">未判定</span>'
            comment = "—"
        lis.append(
            f'<li><div class="sent-head">{chip}<span class="sidx">句 {i}</span></div>'
            f'<p class="src">{_esc(src)}</p><p class="why">{comment}</p></li>')
    return ('<section class="panel sents"><h2>原文逐句判定</h2>'
            f'<ol class="sentlist">{"".join(lis)}</ol></section>')


def _student_page(stem, page, od, ev, errs, located, reasons, ocr_model,
                  scorer_model, advice=None, advice_model="", task="essay",
                  labels=TYPE_LABEL, families=TYPE_FAMILY):
    name = od.get("name") or "（未署名）"
    sid = od.get("student_id") or "（无学号）"
    words = ev.get("word_count", len((od.get("text") or "").split()))
    n_loc = len({loc[2] for loc in located})

    if task == "translation":
        title = f"{name} · 翻译反馈"
        den = " / 15"
        text_head = "译文原文"
        legend = (
            '<span><i style="text-decoration-color:var(--c-correct)">红色波浪线</i> '
            '正确性（语法/拼写/标点/大小写/误译）</span>'
            '<span><i style="text-decoration-color:var(--c-clarity)">蓝色波浪线</i> 用词</span>'
            '<span><i style="text-decoration-color:var(--c-engage)">紫色波浪线</i> 漏译/流畅度</span>')
        total = ev.get("score", "")
        bars = _tr_score_cards(ev)
        sentences_html = _sentences_panel(ev.get("sentences", []))
    elif task == "essay_cet":
        title = f"{name} · 作文反馈（CET）"
        den = " / 15"
        text_head = "作文原文"
        legend = (
            '<span><i style="text-decoration-color:var(--c-correct)">红色波浪线</i> '
            '正确性（语法/拼写/标点/大小写）</span>'
            '<span><i style="text-decoration-color:var(--c-clarity)">蓝色波浪线</i> 用词</span>'
            '<span><i style="text-decoration-color:var(--c-engage)">紫色波浪线</i> 流畅度</span>')
        total = ev.get("score", "")
        bars = _cet_score_cards(ev)
        sentences_html = _cet_dimensions_panel(ev)
    else:
        title = f"{name} · 作文反馈"
        den = " / 100"
        text_head = "作文原文"
        legend = (
            '<span><i style="text-decoration-color:var(--c-correct)">红色波浪线</i> '
            '正确性（语法/拼写/标点/大小写）</span>'
            '<span><i style="text-decoration-color:var(--c-clarity)">蓝色波浪线</i> 用词</span>'
            '<span><i style="text-decoration-color:var(--c-engage)">紫色波浪线</i> 流畅度</span>')
        total = ev.get("total", "")
        subs = ev.get("subscores", {})
        bars = []
        for lbl, key, mx in BAR_DEFS:
            v = subs.get(key, 0)
            bars.append(
                f'<div class="bar"><label><span>{lbl}</span><b>{v}</b>/{mx}</label>'
                f'<div class="track"><div class="fill" style="width:{v / mx * 100:.0f}%"></div></div></div>')
        bars = "".join(bars)
        sentences_html = ""

    flags = "".join(f'<span class="flag">{_esc(r.split(":")[0])}</span>'
                    for r in reasons)
    marked = _marked_html(od.get("text", ""), located, families)

    err_fields = [{"seq": i, "type": e["type"],
                   "label": labels.get(e["type"], e["type"]),
                   "original": _esc(e["original"]),
                   "corrected": _esc(e["corrected"]),
                   "explanation": _esc(e["explanation_zh"])}
                  for i, e in enumerate(errs, 1)]
    items = "".join(
        f'<div class="err-item" data-e="{f["seq"]}">'
        f'<div class="err-head"><span class="badge t-{f["type"]}">{f["label"]}</span>'
        f'<span class="seq">#{f["seq"]}</span></div>'
        f'<div class="pair"><span class="bad">{f["original"]}</span>'
        f'<span class="arr">→</span><span class="good">{f["corrected"]}</span></div>'
        f'<p class="why">{f["explanation"]}</p></div>'
        for f in err_fields)
    errs_js = json.dumps({str(f["seq"]): f for f in err_fields},
                         ensure_ascii=False).replace("</", "<\\/")

    hint = (f'{n_loc}/{len(errs)} 处错误已在原文划线标注，点击划线或下方卡片可查看修改建议'
            if errs else "未发现明显错误")

    practice = ""
    if advice:
        focus_lis = "".join(
            f"<li><b>{_esc(f['point_zh'])}</b><p>{_esc(f['reason_zh'])}</p></li>"
            for f in advice.get("focus", []))
        ex_lis = []
        for ex in advice.get("exercises", []):
            kind_label = {"rewrite": "改写句子", "fill": "填空",
                          "choice": "选择题"}.get(ex["kind"], ex["kind"])
            tgt = (f'<span class="tgt">练点 {ex["target"]}</span>'
                   if ex.get("target") else "")
            hint_html = (f'<p class="why">{_esc(ex["hint_zh"])}</p>'
                         if ex.get("hint_zh") else "")
            ex_lis.append(
                f'<li><div class="ex-head"><span class="badge k-{_esc(ex["kind"])}">'
                f'{kind_label}</span>{tgt}</div>'
                f'<p class="ex-item">{_esc(ex["item"])}</p>'
                f'<details><summary>显示答案</summary>'
                f'<p class="ans">{_esc(ex["answer"])}</p>{hint_html}</details></li>')
        practice = (
            '<section class="panel practice"><h2>重点练习</h2>'
            f'<ol class="focus">{focus_lis}</ol></section>'
            '<section class="panel exsec"><h2>针对性练习<span class="hint">'
            '先自己完成，再点开核对答案</span></h2>'
            f'<ol class="exlist">{"".join(ex_lis)}</ol></section>')

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    advice_credit = (f" · 练习 {_esc(advice_model)}"
                     if advice and advice_model else "")
    return _fill(
        _STUDENT_TMPL,
        title=title, name=_esc(name), sid=_esc(sid),
        stem=_esc(stem), page=page, words=words, flags=flags, total=total,
        den=den, text_head=text_head, legend=legend,
        bars=bars, marked=marked, hint=hint, nerr=len(errs), practice=practice,
        sentences=sentences_html,
        strengths=_esc(ev.get("strengths_zh", "") or "—"),
        comment=_esc(ev.get("overall_comment_zh", "") or "—"),
        items=items, errs_js=errs_js, now=now,
        ocr_model=_esc(ocr_model), scorer_model=_esc(scorer_model) + advice_credit)


_STUDENT_TMPL = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--ink:#1a2233;--mut:#6b7385;--line:#e3e6ee;--bg:#f6f7fa;--card:#fff;
--c-correct:#d64545;--c-clarity:#2f6fd6;--c-engage:#8e44ad;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.7 system-ui,"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;}
.wrap{max-width:1000px;margin:0 auto;padding:22px 18px 80px;}
header.top{display:flex;align-items:center;gap:16px;flex-wrap:wrap;background:var(--card);
border:1px solid var(--line);border-radius:12px;padding:14px 20px;}
h1{margin:0;font-size:22px;}
.meta{color:var(--mut);font-size:13px;margin-top:3px;}
.total{margin-left:auto;text-align:right;}
.total .num{font-size:32px;font-weight:700;}
.total .den{color:var(--mut);}
.back,.print{font-size:13px;color:var(--mut);text-decoration:none;cursor:pointer;
background:none;border:1px solid var(--line);border-radius:8px;padding:4px 10px;}
.back:hover,.print:hover{color:var(--ink);}
.badges{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;}
.flag{font-size:12px;color:#8a6d1a;background:#fdf3d7;border:1px solid #ecd9a0;
border-radius:999px;padding:1px 8px;}
.scores{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:14px 0;}
.bar{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;}
.bar label{display:flex;justify-content:space-between;font-size:13px;color:var(--mut);}
.bar b{color:var(--ink);font-size:15px;}
.track{height:8px;background:#edf0f6;border-radius:999px;margin-top:6px;overflow:hidden;}
.fill{height:100%;background:#4a7fe8;}
main{display:grid;grid-template-columns:5fr 2fr;gap:14px;}
@media(max-width:820px){main{grid-template-columns:1fr}}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 20px;}
.panel h2{margin:0 0 10px;font-size:16px;}
.hint{font-weight:400;font-size:12px;color:var(--mut);margin-left:8px;}
.paper{font-size:16px;line-height:2.1;}
.paper p{margin:0 0 14px;}
.mk{cursor:pointer;border-radius:3px;}
.f-correct{text-decoration:underline wavy var(--c-correct) 1.5px;text-underline-offset:5px;}
.f-clarity{text-decoration:underline wavy var(--c-clarity) 1.5px;text-underline-offset:5px;}
.f-engage{text-decoration:underline wavy var(--c-engage) 1.5px;text-underline-offset:5px;}
.mk:hover,.mk.flash{background:#fff3cd;}
.legend{display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;font-size:12px;color:var(--mut);}
.legend i{font-style:normal;text-decoration:underline wavy 1.5px;text-underline-offset:3px;}
.fb p{margin:6px 0;color:#333;font-size:14px;}
.practice,.exsec{margin-top:14px;}
.focus{margin:0;padding-left:22px;}
.focus li{margin-bottom:10px;}
.focus b{font-size:15px;}
.focus p{margin:3px 0 0;font-size:13px;color:#444;}
.exlist{margin:0;padding-left:22px;}
.exlist li{margin-bottom:14px;}
.ex-head{display:flex;gap:8px;align-items:center;margin-bottom:4px;}
.tgt{font-size:12px;color:var(--mut);background:#eef1f7;border-radius:999px;padding:1px 8px;}
.ex-item{margin:0;font-size:15px;line-height:1.8;}
.k-rewrite{background:#8e44ad}.k-fill{background:#2f6fd6}.k-choice{background:#1e7e34}
details{margin-top:6px;}
summary{cursor:pointer;font-size:13px;color:#2f6fd6;user-select:none;}
details[open] summary{color:var(--mut);}
.ans{margin:6px 0 0;font-size:14px;color:#1e7e34;background:#e9f7ec;
border-radius:6px;padding:6px 10px;display:inline-block;}
@media print{details{display:none!important}}
.errs{margin-top:14px;}
.err-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(430px,1fr));gap:12px;}
.err-item{cursor:pointer;background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:12px 14px;}
.err-item:hover{box-shadow:0 2px 10px rgba(0,0,0,.08);}
.err-head{display:flex;align-items:center;gap:8px;font-size:12px;}
.seq{color:var(--mut);}
.pair{margin:8px 0 4px;font-size:14px;line-height:1.6;}
.bad{color:#b03a3a;background:#fdeeee;border-radius:4px;padding:1px 4px;}
.good{color:#1e7e34;background:#e9f7ec;border-radius:4px;padding:1px 4px;}
.arr{color:var(--mut);margin:0 6px;}
.why{margin:4px 0 0;font-size:13px;color:#444;}
.badge{font-size:12px;color:#fff;border-radius:999px;padding:1px 9px;white-space:nowrap;}
.t-grammar{background:#d64545}.t-spelling{background:#c0392b}
.t-punctuation{background:#e67e22}.t-capitalization{background:#d9a406}
.t-word_choice{background:#2f6fd6}.t-fluency{background:#8e44ad}
.t-mistranslation{background:#b03a3a}.t-omission{background:#5d6d7e}
.btrack{display:flex;gap:4px;margin-top:8px;}
.bseg{flex:1;text-align:center;font-size:11px;color:var(--mut);background:#edf0f6;
border-radius:6px;padding:3px 0;}
.bseg.on{background:#4a7fe8;color:#fff;font-weight:600;}
.vrow{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;}
.vchip{font-size:12px;border-radius:999px;padding:1px 10px;color:#fff;white-space:nowrap;}
.v-good{background:#1e7e34}.v-minor{background:#d9a406}.v-major{background:#d64545}
.v-omitted{background:#5d6d7e}.v-none{background:#9aa3b5}
.dchip{font-size:12px;border-radius:999px;padding:1px 10px;color:#8a6d1a;
background:#fdf3d7;border:1px solid #ecd9a0;white-space:nowrap;}
.bwhy{margin:6px 0 0;font-size:13px;color:#444;}
.sents{margin-top:14px;}
.sentlist{margin:0;padding-left:0;list-style:none;}
.sentlist li{border-top:1px solid var(--line);padding:10px 0;}
.sentlist li:first-child{border-top:none;}
.sent-head{display:flex;gap:10px;align-items:center;font-size:12px;}
.sidx{color:var(--mut);}
.src{margin:6px 0 2px;font-size:15px;}
#card{position:fixed;right:16px;bottom:16px;width:min(440px,92vw);max-height:62vh;
overflow:auto;background:#fff;border:1px solid var(--line);border-radius:12px;
box-shadow:0 8px 30px rgba(0,0,0,.16);padding:12px 14px;z-index:50;}
.card-item+.card-item{border-top:1px solid var(--line);margin-top:8px;padding-top:8px;}
footer{margin-top:24px;color:var(--mut);font-size:12px;}
@media print{
body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact;}
.wrap{max-width:none;padding:0}
#card,.hint,.back,.print{display:none!important}
}
</style>
</head>
<body>
<div class="wrap">
<header class="top">
  <div>
    <h1>__NAME__</h1>
    <div class="meta">学号 __SID__ · __STEM__ 第__PAGE__页 · __WORDS__词
      <span class="badges">__FLAGS__</span></div>
  </div>
  <div class="total"><span class="num">__TOTAL__</span><span class="den">__DEN__</span></div>
  <button class="print" onclick="window.print()">打印</button>
  <a class="back" href="index.html">← 返回列表</a>
</header>
<section class="scores">__BARS__</section>
<main>
  <section class="panel">
    <h2>__TEXT_HEAD__<span class="hint">__HINT__</span></h2>
    <div class="paper">__MARKED__</div>
    <div class="legend">
      __LEGEND__
    </div>
  </section>
  <section class="panel">
    <div class="fb"><h2>优点</h2><p>__STRENGTHS__</p></div>
    <div class="fb"><h2>改进建议</h2><p>__COMMENT__</p></div>
  </section>
</main>
__SENTENCES____PRACTICE__
<section class="errs panel">
  <h2>错误列表（__NERR__）</h2>
  <div class="err-grid">__ITEMS__</div>
</section>
<footer>__NOW__ 生成 · OCR __OCR_MODEL__ · 评分 __SCORER_MODEL__ · 本页含学生信息，仅供本地使用</footer>
</div>
<aside id="card" hidden></aside>
<script>
const ERR = __ERRS_JS__;
const card = document.getElementById('card');
card.addEventListener('click', e => e.stopPropagation());
function item(e){
  return '<div class="card-item"><div class="err-head">'
   + '<span class="badge t-' + e.type + '">' + e.label + '</span>'
   + '<span class="seq">#' + e.seq + '</span></div>'
   + '<div class="pair"><span class="bad">' + e.original + '</span>'
   + '<span class="arr">→</span><span class="good">' + e.corrected + '</span></div>'
   + '<p class="why">' + e.explanation + '</p></div>';
}
function fill(ids){ card.innerHTML = ids.map(i => item(ERR[i])).join(''); card.hidden = false; }
function flash(seq){
  document.querySelectorAll('.mk').forEach(m => {
    if (m.dataset.e.split(' ').indexOf(seq) >= 0){
      m.classList.add('flash');
      setTimeout(() => m.classList.remove('flash'), 1200);
    }
  });
}
document.addEventListener('click', ev => {
  const mk = ev.target.closest('.mk');
  const it = ev.target.closest('.err-item');
  if (mk){ ev.stopPropagation(); fill(mk.dataset.e.split(' ')); }
  else if (it){ ev.stopPropagation(); fill([it.dataset.e]); flash(it.dataset.e); }
  else card.hidden = true;
});
</script>
</body>
</html>
"""


_INDEX_TITLE = "作文批改总览"
_INDEX_TITLE_TR = "翻译批改总览"
_INDEX_TITLE_CET = "作文批改总览（CET /15）"
_INDEX_THEAD = """<th data-k="name">姓名</th><th data-k="id">学号</th><th data-k="pdf">卷 · 页</th>
<th data-k="words">词数</th><th data-k="c">内容</th><th data-k="o">结构</th>
<th data-k="l">语言</th><th data-k="v">词汇</th><th data-k="total">总分</th>
<th data-k="errs">错误</th><th>状态</th>"""
_INDEX_THEAD_TR = """<th data-k="name">姓名</th><th data-k="id">学号</th><th data-k="pdf">卷 · 页</th>
<th data-k="words">词数</th><th data-k="band">档次</th><th data-k="total">得分</th>
<th data-k="errs">错误</th><th>状态</th>"""


def _index_page(rows, task="essay"):
    translation = task == "translation"
    banded = task in ("translation", "essay_cet")
    key = "score" if banded else "total"
    scored = [r for r in rows if r[key] is not None]
    stats = ""
    if scored:
        totals = [r[key] for r in scored]
        stats = (f"<span>已评分 {len(scored)} 篇</span><span>平均 {statistics.mean(totals):.1f}</span>"
                 f"<span>中位 {statistics.median(totals):.0f}</span>"
                 f"<span>错误共 {sum(r['n_err'] for r in rows)} 处</span>"
                 f"<span>需复核 {sum(1 for r in rows if r['reasons'])} 页</span>")

    trs = []
    for r in rows:
        s = r["subs"]
        name = (_esc(r["name"]) or "（未署名）")
        if r["href"]:
            name = f'<a href="{r["href"]}">{name}</a>'
        if r["blank"]:
            status = '<span class="gray">空白页</span>'
        elif r["reasons"]:
            status = (f'<span class="fl" title="{_esc("; ".join(r["reasons"]))}">'
                      f'⚑ {len(r["reasons"])}</span>')
        else:
            status = '<span class="ok">✓</span>'
        hay = " ".join([r["name"], r["sid"], r["stem"]]).casefold()
        if banded:
            attrs = (f'data-vband="{_esc(r["band"] or "")}" '
                     f'data-vtotal="{"" if r["score"] is None else r["score"]}" '
                     f'data-verrs="{r["n_err"]}">')
            tds = (f"<td>{name}</td><td>{_esc(r['sid'])}</td>"
                   f"<td>{r['stem'].split('_')[-1]} · p{r['page']}</td>"
                   f"<td>{r['words']}</td><td>{_esc(r['band'] or '')}</td>"
                   f"<td class='tot'>{'' if r['score'] is None else r['score']}</td>"
                   f"<td>{r['n_err']}</td><td>{status}</td>")
        else:
            attrs = (f'data-vc="{s.get("content", "")}" data-vo="{s.get("organization", "")}" '
                     f'data-vl="{s.get("language_accuracy", "")}" data-vv="{s.get("vocabulary_fluency", "")}" '
                     f'data-vtotal="{"" if r["total"] is None else r["total"]}" '
                     f'data-verrs="{r["n_err"]}">')
            tds = (f"<td>{name}</td><td>{_esc(r['sid'])}</td>"
                   f"<td>{r['stem'].split('_')[-1]} · p{r['page']}</td>"
                   f"<td>{r['words']}</td><td>{s.get('content', '')}</td>"
                   f"<td>{s.get('organization', '')}</td><td>{s.get('language_accuracy', '')}</td>"
                   f"<td>{s.get('vocabulary_fluency', '')}</td>"
                   f"<td class='tot'>{'' if r['total'] is None else r['total']}</td>"
                   f"<td>{r['n_err']}</td><td>{status}</td>")
        trs.append(
            f'<tr data-s="{_esc(hay)}" '
            f'data-vname="{_esc(r["name"])}" data-vid="{_esc(r["sid"])}" '
            f'data-vpdf="{r["stem"]} p{r["page"]}" data-vwords="{r["words"]}" '
            + attrs + tds + "</tr>")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return _fill(_INDEX_TMPL,
                 title=(_INDEX_TITLE_TR if translation
                        else _INDEX_TITLE_CET if banded else _INDEX_TITLE),
                 thead=_INDEX_THEAD_TR if banded else _INDEX_THEAD,
                 stats=stats, rows="".join(trs), now=now)


_INDEX_TMPL = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--ink:#1a2233;--mut:#6b7385;--line:#e3e6ee;--bg:#f6f7fa;--card:#fff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.6 system-ui,"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;}
.wrap{max-width:1180px;margin:0 auto;padding:24px 18px 60px;}
h1{font-size:22px;margin:0 0 6px;}
.stats{display:flex;gap:10px;flex-wrap:wrap;color:var(--mut);font-size:13px;margin-bottom:14px;}
.stats span{background:var(--card);border:1px solid var(--line);border-radius:999px;padding:3px 12px;}
.bar2{display:flex;gap:10px;margin-bottom:14px;flex-wrap:wrap;}
#q{flex:1;min-width:220px;padding:8px 12px;border:1px solid var(--line);
border-radius:10px;font-size:14px;background:var(--card);}
table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--line);border-radius:12px;overflow:hidden;font-size:14px;}
thead th{position:sticky;top:0;background:#eef1f7;text-align:left;padding:9px 10px;
cursor:pointer;user-select:none;white-space:nowrap;font-size:13px;}
thead th:hover{background:#e4e9f2;}
tbody td{padding:8px 10px;border-top:1px solid var(--line);white-space:nowrap;}
tbody tr:hover{background:#f2f6ff;}
td.tot{font-weight:700;}
a{color:#2f6fd6;text-decoration:none;}
a:hover{text-decoration:underline;}
.fl{color:#8a6d1a;cursor:help;}
.ok{color:#1e7e34;}
.gray{color:var(--mut);}
footer{margin-top:18px;color:var(--mut);font-size:12px;}
</style>
</head>
<body>
<div class="wrap">
<h1>__TITLE__</h1>
<div class="stats">__STATS__</div>
<div class="bar2"><input id="q" type="search" placeholder="搜索姓名 / 学号 / 卷号…"></div>
<table id="tbl">
<thead><tr>
__THEAD__
</tr></thead>
<tbody>__ROWS__</tbody>
</table>
<footer>__NOW__ 生成 · 点击表头排序 · 本页含学生信息，仅供本地使用</footer>
</div>
<script>
const tbl = document.getElementById('tbl');
document.getElementById('q').addEventListener('input', function(){
  const q = this.value.trim().toLowerCase();
  for (const tr of tbl.tBodies[0].rows)
    tr.hidden = q && tr.dataset.s.indexOf(q) < 0;
});
let cur = null;
tbl.tHead.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => {
  const k = th.dataset.k, asc = cur !== k;
  cur = asc ? k : null;
  const rows = [...tbl.tBodies[0].rows];
  rows.sort((a, b) => {
    const x = a.dataset['v' + k] || '', y = b.dataset['v' + k] || '';
    const nx = parseFloat(x), ny = parseFloat(y);
    const c = (!isNaN(nx) && !isNaN(ny)) ? nx - ny : x.localeCompare(y, 'zh');
    return asc ? c : -c;
  });
  rows.forEach(r => tbl.tBodies[0].appendChild(r));
});
</script>
</body>
</html>
"""
