"""Email each student their HTML feedback page + their own scanned page,
matched by student ID.

Data: an email-list xlsx with 学号/邮箱 columns (default
userinfo/emails.xlsx; --form points at another list), <outdir>/html/*.html,
<workdir>/ocr_results.jsonl, <pdf-dir>/*.pdf. Sender account + SMTP auth
code live in .env (email=..., code=...); QQ Mail SMTP is the default
(SMTP_HOST/SMTP_PORT below -- change for another provider).

Typical batch run:
  --task translation --workdir work_w3 --outdir reports_w3 --pdf-dir scans_w3
(--task switches the subject/body/attachment wording; the send log defaults
to <workdir>/email_log.jsonl, so each batch keeps its own resumable log).

Each student receives exactly TWO attachments about THEMSELVES only:
  英语作文反馈_{sid}.html -- their feedback page
  英语作文扫描_{sid}.pdf  -- a one-page PDF extracted from their scan
(translation batch: 英语翻译反馈/英语翻译扫描). Single-page PDFs are extracted
once into <workdir>/page_pdfs/ and cached. Never attach a whole source PDF
or anyone else's page.

Modes:
  --dry-run     (default) match report only, sends nothing
  --test        send ONE email to the sender's own address
  --send        batch-send all matched, not-yet-sent students
  --only S:P    restrict to specific pages and ignore the send log (targeted
                re-send after an ID correction; combine with --send/--test)
  --exclude S:P hold specific pages back from this send (repeatable)
Every send is checkpointed in the log, resumable; rerun skips sent ones.
Email addresses that appear for 2+ different student IDs are held back as
ambiguous and reported.
"""

import argparse
import json
import os
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium

import store

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

XLSX = Path("userinfo/emails.xlsx")
HTML_DIR = Path("reports/html")
SRC_PDF_DIRS = [Path("scans")]
PAGE_PDF_DIR = Path("work/page_pdfs")
LOG_PATH = Path("work/email_log.jsonl")
MATCH_CSV = Path("reports/email_match.csv")
UNMATCHED_CSV = Path("reports/email_unmatched_form.csv")
SUBJECT = "英语作文批改反馈"
BODY = """同学你好：

你的英语作文已完成批改。请下载附件，用浏览器（Chrome/Edge 等）打开其中的 HTML 文件即可查看：

  · 作文得分与分项评分
  · 原文逐句错误标注（点击划线处可见修改建议）
  · 教师评语与针对性练习

另一个 PDF 附件是你本次作文的扫描原件，供对照查看。

两个附件均为自包含文件，无需联网即可打开。如有疑问请与老师联系。

（本邮件由批改系统自动发送）"""
SUBJECT_TR = "英语翻译批改反馈"
BODY_TR = """同学你好：

你的英语翻译（汉译英）已完成批改。请下载附件，用浏览器（Chrome/Edge 等）打开其中的 HTML 文件即可查看：

  · 翻译得分与档次（满分 15 分）
  · 原文逐句判定与译文错误标注（点击划线处可见修改建议）
  · 教师评语与针对性练习

另一个 PDF 附件是你本次翻译的扫描原件，供对照查看。

两个附件均为自包含文件，无需联网即可打开。如有疑问请与老师联系。

（本邮件由批改系统自动发送）"""
FEEDBACK_FMT = "英语作文反馈_{sid}.html"
SCAN_FMT = "英语作文扫描_{sid}.pdf"
FEEDBACK_FMT_TR = "英语翻译反馈_{sid}.html"
SCAN_FMT_TR = "英语翻译扫描_{sid}.pdf"
SEND_INTERVAL = 2.0  # seconds between sends; QQ SMTP throttles bursts
SMTP_HOST, SMTP_PORT = "smtp.qq.com", 465


def load_env(path=".env"):
    env = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def load_contacts():
    """{(id): email} from the xlsx; IDs normalized to digit strings."""
    ws = openpyxl.load_workbook(XLSX, read_only=True, data_only=True).worksheets[0]
    contacts, bad_rows = {}, []
    header = None
    for row in ws.iter_rows(values_only=True):
        if header is None:
            header = [str(c or "").strip() for c in row]
            id_col = header.index("学号")
            mail_col = header.index("邮箱")
            continue
        raw_id, mail = row[id_col], row[mail_col]
        sid = re.sub(r"\D", "", str(raw_id if raw_id is not None else ""))
        mail = str(mail or "").strip()
        if not sid or "@" not in mail:
            bad_rows.append((raw_id, mail))
            continue
        if sid in contacts and contacts[sid] != mail:
            bad_rows.append((sid, f"conflict: {contacts[sid]} vs {mail}"))
            continue
        contacts[sid] = mail
    return contacts, bad_rows


def extract_page_pdf(stem, page):
    """One-page PDF for a single student, extracted from their scan and cached
    in work/page_pdfs/. Returns the path, or None if extraction fails."""
    out = PAGE_PDF_DIR / f"{stem}_p{page:03d}.pdf"
    if out.exists() and out.stat().st_size > 1024:
        return out
    src = next((d / f"{stem}.pdf" for d in SRC_PDF_DIRS if (d / f"{stem}.pdf").exists()),
               None)
    if src is None:
        return None
    PAGE_PDF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.pdf")
    sdoc = ddoc = None
    try:
        sdoc = pdfium.PdfDocument(str(src))
        if not 1 <= page <= len(sdoc):
            return None
        ddoc = pdfium.PdfDocument.new()
        ddoc.import_pages(sdoc, pages=[page - 1])  # zero-based index
        if len(ddoc) != 1:
            return None
        ddoc.save(str(tmp))
        tmp.replace(out)
        return out
    except Exception:
        if tmp.exists():
            tmp.unlink()
        return None
    finally:
        for doc in (ddoc, sdoc):
            if doc is not None:
                doc.close()


def build_plan(ocr_results, eval_results, contacts):
    """One row per scored page: (sid, name, html_path, email or None, reason)."""
    plan = []
    email_owner = {}
    for sid, mail in contacts.items():
        email_owner.setdefault(mail.casefold(), []).append(sid)
    ambiguous = {m for m, owners in email_owner.items() if len(set(owners)) > 1}

    for (stem, page), rec in sorted(ocr_results.items()):
        od = rec.get("data") or {}
        sid = od.get("student_id") or ""
        ev = eval_results.get((stem, page))
        html = HTML_DIR / f"{stem}_p{page:03d}.html"
        if not (ev or {}).get("data") or not html.exists():
            continue  # unscored / blank page -- nothing to send
        mail, reason = None, ""
        page_pdf = None
        if not sid:
            reason = "ocr_missing_id"
        elif sid not in contacts:
            reason = "no_email_in_form"
        elif contacts[sid].casefold() in ambiguous:
            reason = "ambiguous_email"
        else:
            mail = contacts[sid]
            page_pdf = extract_page_pdf(stem, page)
            if page_pdf is None:
                mail, reason = None, "page_pdf_failed"
        plan.append({"sid": sid, "name": od.get("name", ""),
                     "pdf": stem, "page": page,
                     "html": str(html), "page_pdf": str(page_pdf) if page_pdf else "",
                     "email": mail, "reason": reason})
    return plan, ambiguous


def write_match_csv(plan, contacts):
    import csv
    with open(MATCH_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "name", "pdf", "page", "email", "status"])
        for r in plan:
            w.writerow([r["sid"], r["name"], r["pdf"], r["page"],
                        r["email"] or "", r["reason"] or "ready"])
    # Form respondents with no matched essay page -- they expect an email but
    # won't get one; the teacher's follow-up list.
    matched = {r["sid"] for r in plan if r["sid"]}
    unmatched = sorted(set(contacts) - matched)
    with open(UNMATCHED_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "email", "note"])
        for sid in unmatched:
            w.writerow([sid, contacts[sid], "已交邮箱但未匹配到作文页"])
    return len(unmatched)


def connect(env):
    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ctx, timeout=60)
    smtp.login(env["email"], env["code"])
    return smtp


def make_message(sender, to_mail, row):
    msg = EmailMessage()
    msg["Subject"] = SUBJECT
    msg["From"] = formataddr(("英语写作批改", sender))
    msg["To"] = to_mail
    msg.set_content(BODY)
    msg.add_attachment(
        Path(row["html"]).read_bytes(), maintype="text", subtype="html",
        filename=FEEDBACK_FMT.format(sid=row["sid"]))
    msg.add_attachment(
        Path(row["page_pdf"]).read_bytes(), maintype="application",
        subtype="pdf", filename=SCAN_FMT.format(sid=row["sid"]))
    return msg


def smtp_send(smtp, sender, to_mail, row):
    smtp.send_message(make_message(sender, to_mail, row))


def main():
    global XLSX
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--send", action="store_true", help="batch-send matched students")
    g.add_argument("--test", action="store_true", help="send one email to yourself")
    ap.add_argument("--log", default=None,
                    help="send checkpoint log (default <workdir>/email_log.jsonl; "
                         "use a fresh file for a new round)")
    ap.add_argument("--only", action="append", default=[], metavar="STEM:PAGE",
                    help="send only these pages (repeatable), ignoring the send "
                         "log -- targeted re-send after an ID fix")
    ap.add_argument("--exclude", action="append", default=[], metavar="STEM:PAGE",
                    help="hold these pages back from this send (repeatable)")
    ap.add_argument("--form", default=str(XLSX),
                    help="email-list xlsx with 学号/邮箱 columns (default "
                         "userinfo/emails.xlsx)")
    ap.add_argument("--workdir", default="work",
                    help="batch workdir (ocr/eval jsonl, page_pdfs cache, "
                         "default send log)")
    ap.add_argument("--outdir", default="reports",
                    help="outdir whose html/ holds the feedback pages; match "
                         "CSVs are written here")
    ap.add_argument("--pdf-dir", default="scans",
                    help="directory with the source scan PDFs (comma-separated "
                         "list OK when the batch spans several folders)")
    ap.add_argument("--task", default="essay",
                    choices=["essay", "translation", "essay_cet"],
                    help="wording of subject/body/attachment names "
                         "(essay_cet keeps essay wording)")
    args = ap.parse_args()

    global HTML_DIR, SRC_PDF_DIRS, PAGE_PDF_DIR, MATCH_CSV, UNMATCHED_CSV
    global SUBJECT, BODY, FEEDBACK_FMT, SCAN_FMT
    XLSX = Path(args.form)
    workdir = Path(args.workdir)
    HTML_DIR = Path(args.outdir) / "html"
    SRC_PDF_DIRS = [Path(d) for d in args.pdf_dir.split(",") if d.strip()]
    PAGE_PDF_DIR = workdir / "page_pdfs"
    MATCH_CSV = Path(args.outdir) / "email_match.csv"
    UNMATCHED_CSV = Path(args.outdir) / "email_unmatched_form.csv"
    if args.task == "translation":
        SUBJECT, BODY = SUBJECT_TR, BODY_TR
        FEEDBACK_FMT, SCAN_FMT = FEEDBACK_FMT_TR, SCAN_FMT_TR
    log_path = Path(args.log) if args.log else workdir / "email_log.jsonl"

    env = load_env()
    if not env.get("email") or not env.get("code"):
        sys.exit(".env must define email= and code=")
    sender = env["email"]

    contacts, bad_rows = load_contacts()
    ocr_results = store.load(workdir / "ocr_results.jsonl")
    eval_results = store.load(workdir / "eval_results.jsonl")
    plan, ambiguous = build_plan(ocr_results, eval_results, contacts)
    n_unmatched = write_match_csv(plan, contacts)

    ready = [r for r in plan if r["email"]]
    if args.only:
        keys = set()
        for spec in args.only:
            stem, page = spec.rsplit(":", 1)
            keys.add((stem, int(page)))
        ready = [r for r in ready if (r["pdf"], r["page"]) in keys]
        if not ready:
            sys.exit(f"--only matched nothing sendable (keys: {sorted(keys)})")
    if args.exclude:
        ex = set()
        for spec in args.exclude:
            stem, page = spec.rsplit(":", 1)
            ex.add((stem, int(page)))
        n_before = len(ready)
        ready = [r for r in ready if (r["pdf"], r["page"]) not in ex]
        print(f"[mail] holding {n_before - len(ready)} page(s) via --exclude")
    reasons = {}
    for r in plan:
        if r["reason"]:
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    print(f"[mail] form rows: {len(contacts)} valid ({len(bad_rows)} bad) | "
          f"scored pages: {len(plan)} | sendable: {len(ready)} | "
          f"held: {reasons or 'none'}")
    if ambiguous:
        print(f"[mail] WARNING emails owned by 2+ student IDs: {len(ambiguous)}")
    if bad_rows:
        print(f"[mail] bad form rows: {bad_rows[:5]}")
    unmatched_form = sorted(set(contacts) - {r["sid"] for r in plan})
    if unmatched_form:
        print(f"[mail] form IDs with no scored page: {len(unmatched_form)} "
              f"(e.g. {unmatched_form[:5]}) -> {UNMATCHED_CSV}")

    if not args.send and not args.test:
        for r in ready[:5]:
            print(f"  e.g. {r['sid']} {r['name']} -> {r['email'][:3]}***@"
                  f"{r['email'].split('@')[1]}  <- {Path(r['html']).name} + "
                  f"{Path(r['page_pdf']).name}")
        print("[mail] dry run (no emails sent); rerun with --send")
        return

    sent_log = store.load(log_path) if log_path.exists() else {}
    smtp = connect(env)
    try:
        if args.test:
            row = ready[0] if ready else sys.exit("nothing sendable to test with")
            smtp_send(smtp, sender, sender, row)  # to self
            print(f"[mail] TEST sent to {sender} "
                  f"(attachment of {row['sid']} {row['name']})")
            return
        n, errs = 0, 0
        for i, row in enumerate(ready, 1):
            key = (row["pdf"], row["page"])
            prev = sent_log.get(key)
            if prev and prev.get("status") == "sent" and not args.only:
                continue  # --only is an explicit targeted re-send
            try:
                smtp_send(smtp, sender, row["email"], row)
                rec = {"pdf": row["pdf"], "page": row["page"], "sid": row["sid"],
                       "to": row["email"], "status": "sent", "ts": _now()}
            except smtplib.SMTPException as e:
                rec = {"pdf": row["pdf"], "page": row["page"], "sid": row["sid"],
                       "to": row["email"], "status": "error", "error": str(e)[:200],
                       "ts": _now()}
                errs += 1
                smtp.quit()
                smtp = connect(env)  # fresh session after a failure
            store.append(log_path, rec)
            sent_log[key] = rec
            n += 1
            print(f"[mail {i}/{len(ready)}] {row['sid']} {row['name']} -> "
                  f"{row['email'][:3]}***: {rec['status']}", flush=True)
            time.sleep(SEND_INTERVAL)
        print(f"[mail] done: {n} attempted, {errs} errors "
              f"(see {log_path}; rerun --send to retry errors)")
    finally:
        try:
            smtp.quit()
        except Exception:
            pass


def _now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


if __name__ == "__main__":
    main()
