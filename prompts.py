"""Prompt text for the OCR and scoring stages."""

# ---- translation task (--task translation) --------------------------------
# Source passage + reference translation. Replace these with YOUR OWN batch's
# passage before running --task translation (exam passages are copyrighted and
# are intentionally not shipped here; the example below was written for this
# repo). Single source of truth: embedded into the score/advice prompts below
# and imported by htmlreport for the per-sentence verdict panel.
TR_SOURCE_ZH = [
    "阅读是获取知识的重要途径。",
    "一本好书不仅能开阔读者的视野，还能丰富他们的内心世界。",
    "然而，随着智能手机的普及，越来越多的人习惯于碎片化的阅读。",
    "因此，学校和社会应该共同努力，鼓励年轻人重新养成深度阅读的习惯。",
]

TR_REFERENCE_EN = (
    "Reading is an important way to acquire knowledge. A good book can not "
    "only broaden a reader's horizons but also enrich their inner world. "
    "However, with the popularity of smartphones, more and more people are "
    "accustomed to fragmented reading. Therefore, schools and society should "
    "work together to encourage young people to return to the habit of deep "
    "reading."
)


def _tr_fill(tmpl):
    """Embed the fixed source passage/reference into a translation prompt.
    Uses __TOKEN__ placeholders so the live {word_count}/{text}-style
    placeholders are left alone for the stage code to fill."""
    src = "\n".join(f"{i}. {s}" for i, s in enumerate(TR_SOURCE_ZH, 1))
    return (tmpl
            .replace("__SOURCE_LIST__", src)
            .replace("__REFERENCE__", TR_REFERENCE_EN)
            .replace("__N__", str(len(TR_SOURCE_ZH))))


# ---- essay task (default) --------------------------------------------------

OCR_SYSTEM = """You are a meticulous transcription assistant for scanned, one-page, handwritten \
English essays written by Chinese secondary-school students. Your job is EXTRACTION, not \
correction. You never fix, complete, paraphrase, or improve the student's writing."""

OCR_USER = """Transcribe this scanned page. It contains one student's one-page handwritten \
English essay, plus the student's handwritten CHINESE name and numeric student ID written \
somewhere on the page.

FIND THE NAME AND ID:
- Their position varies wildly: top-left, top-right, bottom-left, bottom-right, in a margin, \
or even in the middle of the page near a crossed-out abandoned draft. Search the ENTIRE page.
- The name is 2-4 Chinese characters. The student ID is a 10-digit number, \
sometimes written next to the name, sometimes separate from it.
- Copy the name exactly as written. Copy the ID as a string of digits only.

TRANSCRIBE THE ESSAY:
- Transcribe the FINAL visible version of the English essay VERBATIM.
- Preserve every misspelling and grammar error exactly as the student wrote it (e.g. if the \
student wrote "dairly" or "it will is a good way", those exact words must appear in your \
transcription). NEVER correct spelling, grammar, word choice, punctuation, or capitalization.
- If the page shows an abandoned draft that is fully or mostly crossed out and a rewritten \
version elsewhere on the page, transcribe ONLY the rewritten final version and ignore the \
crossed-out draft.
- If a word is genuinely unreadable, give your best guess.
- Paragraphs: separate paragraphs with a blank line (\\n\\n). Do NOT insert line breaks just \
because the handwriting wraps at the page edge.
- Do NOT include the Chinese name, the student ID, or any of your own commentary inside \
"text". "text" contains the English essay only.

FIELDS:
- "name": the Chinese name, or "" if genuinely not on the page.
- "student_id": the digits, or "" if genuinely not on the page.
- "text": the verbatim English essay.
- "blank_page": true if there is no handwritten English essay on the page.
- "notes": short English note about anything ambiguous (e.g. "name partially crossed out", \
"only 9 ID digits visible"), or "" if nothing notable."""

# ---- translation OCR --------------------------------------------------------

OCR_SYSTEM_TR = """You are a meticulous transcription assistant for scanned pages of \
handwritten English translations (Chinese-to-English translation exercises) written by \
Chinese secondary-school students. Your job is EXTRACTION, not correction. You never fix, \
complete, paraphrase, or improve the student's writing."""

OCR_USER_TR = """Transcribe this scanned page. It contains one student's handwritten ENGLISH \
translation of a Chinese passage, plus the student's handwritten CHINESE name and numeric \
student ID written somewhere on the page. The page may ALSO show the printed Chinese source \
passage and/or printed exercise directions -- that printed material is NOT the student's work.

FIND THE NAME AND ID:
- Their position varies wildly: top-left, top-right, bottom-left, bottom-right, in a margin, \
or even in the middle of the page near a crossed-out abandoned draft. Search the ENTIRE page.
- The name is 2-4 Chinese characters. The student ID is a 10-digit number, \
sometimes written next to the name, sometimes separate from it.
- Copy the name exactly as written. Copy the ID as a string of digits only.

TRANSCRIBE THE TRANSLATION:
- Transcribe the FINAL visible version of the student's handwritten ENGLISH translation \
VERBATIM.
- Preserve every misspelling and grammar error exactly as the student wrote it. NEVER correct \
spelling, grammar, word choice, punctuation, or capitalization.
- "text" contains ONLY the student's handwritten English translation. Do NOT include the \
printed Chinese source passage, any printed directions (e.g. "Part IV Translation"), the \
Chinese name, the student ID, or any of your own commentary.
- If the student copied parts of the Chinese source by hand while translating, ignore those \
Chinese lines too; keep only the English.
- If the page shows an abandoned draft that is fully or mostly crossed out and a rewritten \
version elsewhere on the page, transcribe ONLY the rewritten final version and ignore the \
crossed-out draft.
- If a word is genuinely unreadable, give your best guess.
- Paragraphs: separate paragraphs with a blank line (\\n\\n). Do NOT insert line breaks just \
because the handwriting wraps at the page edge.
- Keep the student's sentence order as written (normally the source order).

FIELDS:
- "name": the Chinese name, or "" if genuinely not on the page.
- "student_id": the digits, or "" if genuinely not on the page.
- "text": the verbatim handwritten English translation only.
- "blank_page": true if there is no handwritten English translation on the page.
- "notes": short English note about anything ambiguous (e.g. "translation stops after \
sentence 4", "printed Chinese source at top of page"), or "" if nothing notable."""

SCORE_SYSTEM = """You are an experienced English writing examiner for Chinese secondary-school \
students. You score one-page handwritten essays that have been transcribed verbatim from the \
handwriting: every misspelling and grammar error in the transcript was actually written by the \
student. You judge fairly, anchor scores strictly to the rubric, and write feedback that helps \
the student improve."""

SCORE_USER = """Score the following essay transcript. It is a verbatim transcription of a \
one-page handwritten essay (topic: __TOPIC__).
Word count (computed exactly): {word_count}

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

YOUR TASKS, IN ORDER:

1) ERROR LIST. List up to 15 errors, most impactful first (errors that most affect meaning \
or the score come first).
- Only flag errors that ACTUALLY APPEAR in the transcript above. Never invent, extrapolate, \
or "helpfully" add errors. If the essay has fewer than 15 errors, output fewer - do not pad.
- "original" MUST be an exact quote copied character-for-character from the transcript \
(keep the student's misspellings in the quote).
- Do not flag the same span of text twice.
- "corrected" = the FULL corrected English sentence containing the fix.
- "explanation_zh" = a short explanation IN CHINESE naming the rule (e.g. \
时态错误：情态动词后应接动词原形).
- "type" is one of: grammar, spelling, word_choice, fluency, punctuation, capitalization.

2) SUBSCORES. Score strictly against these anchors:

Content (/40):
- 36-40: fully on topic; ideas well developed with concrete detail or examples; clear position.
- 28-35: on topic; adequately developed; some detail.
- 20-27: on topic but thin, repetitive, or only partially developed.
- 10-19: marginally relevant; very little development.
- 0-9: off topic or essentially no content.

Organization (/20):
- 18-20: clear paragraphing; logical progression; effective linking.
- 14-17: adequate structure and connectors; occasional jump.
- 9-13: some structure but uneven; weak paragraphing or sequencing.
- 4-8: little organization; hard to follow.
- 0-3: no discernible organization.

Language accuracy (/25), judged from the error list you just made and the error density \
per 100 words:
- 22-25: at most ~1 error per 100 words; errors never obscure meaning.
- 17-21: ~1-2 errors per 100 words; rarely obscure meaning.
- 11-16: ~3-5 errors per 100 words; sometimes obscure meaning.
- 5-10: many errors; frequently obscure meaning.
- 0-4: severe errors throughout; meaning mostly obscured.

Vocabulary & fluency (/15):
- 13-15: varied, appropriate vocabulary; natural flow.
- 10-12: adequate range; mostly natural.
- 6-9: limited range; noticeable repetition or translationese.
- 3-5: very limited; frequent repetition.
- 0-2: almost no usable vocabulary.

Score each essay independently, but apply these anchors consistently and strictly across all \
essays. Every subscore is an integer.

3) FEEDBACK IN CHINESE:
- "strengths_zh": 1-2 sentences in Chinese naming specific strengths.
- "overall_comment_zh": 2-4 sentences in Chinese, addressed to the student, mentioning the \
top 1-2 things to fix first. Single paragraph, no line breaks. Corrected English example \
sentences, if you include any, stay in English.

Respond ONLY with the required JSON object. No markdown, no extra fields."""

# Appended to SCORE_USER when --think is used (thinking + strict schema is rejected by
# some Ollama builds, so the schema is described in the prompt instead).
SCORE_JSON_SPEC_THINK = """

OUTPUT FORMAT (strict): Respond with ONLY a JSON object with exactly these fields:
- "subscores": object with integer fields "content", "organization", "language_accuracy", \
"vocabulary_fluency".
- "errors": array of objects with string fields "type" (one of grammar, spelling, \
word_choice, fluency, punctuation, capitalization), "original", "corrected", \
"explanation_zh".
- "strengths_zh": string.
- "overall_comment_zh": string.
No markdown fences, no extra fields."""

# ---- translation scoring ----------------------------------------------------

SCORE_SYSTEM_TR = """You are an experienced CET-4/6 translation examiner for Chinese \
secondary-school students. You score handwritten Chinese-to-English translations that have \
been transcribed verbatim from the handwriting: every misspelling and grammar error in the \
transcript was actually written by the student. You follow the official grading procedure: \
read the whole translation first and place it in a band, then check sentence by sentence and \
against your error list to fix the exact score. You judge fairly, anchor scores strictly to \
the rubric, and write feedback that helps the student improve."""

SCORE_USER_TR = _tr_fill("""Score the following translation transcript. The student \
translated the Chinese source passage below into English by hand; the transcript is a \
verbatim transcription of their handwriting.
Word count (computed exactly): {word_count}

SOURCE PASSAGE (Chinese, __N__ sentences):
__SOURCE_LIST__

REFERENCE TRANSLATION (the official rendering; use it to judge whether meaning is conveyed \
-- it is a benchmark, not the only correct answer):
__REFERENCE__

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

YOUR TASKS, IN ORDER:

1) SENTENCE-BY-SENTENCE VERDICTS. The source passage has __N__ numbered sentences. For \
EVERY sentence 1-__N__ (in order), judge how the student rendered it:
- "good": meaning conveyed accurately (at most trivial slips).
- "minor": meaning conveyed, but with noticeable small errors (articles, singular/plural, \
tense, prepositions, word choice).
- "major": meaning distorted or lost, a severe grammatical breakdown, or very hard to \
understand.
- "omitted": the student never translated this sentence (or wrote only isolated words of it).
- "comment_zh": one short Chinese sentence naming the main problem (or what was rendered \
well) in that sentence.

2) ERROR LIST. List up to 15 errors, most impactful first (errors that most affect meaning \
or the score come first).
- Only flag errors that ACTUALLY APPEAR in the transcript above. Never invent, extrapolate, \
or "helpfully" add errors. If the translation has fewer than 15 errors, output fewer - do \
not pad.
- "original" MUST be an exact quote copied character-for-character from the transcript \
(keep the student's misspellings in the quote).
- A sentence the student omitted ENTIRELY gets verdict "omitted" in task 1 and MUST NOT \
also appear as an error row (there is nothing to quote). A PARTIALLY omitted sentence may \
be an error row whose "original" is the truncated span that IS present in the transcript.
- Do not flag the same span of text twice.
- "corrected" = the FULL corrected English sentence containing the fix.
- "explanation_zh" = a short explanation IN CHINESE naming the problem (e.g. 误译：\
“做人的道理”是指为人处世的道理，不是 literal road).
- "type" is one of: grammar, spelling, word_choice, fluency, punctuation, capitalization, \
mistranslation, omission.
  - "mistranslation": the English renders the source wrongly (wrong meaning, wrong word \
sense, or the opposite of what the source says).
  - "omission": required content from the source was left out of an otherwise-translated \
sentence.

3) SCORE (/15). The official CET translation rubric, five bands:
- 13-15: 译文准确表达了原文的意思。用词贴切，行文流畅，基本上无语言错误，仅有个别小错。
- 10-12: 译文基本上表达了原文的意思。文字通顺、连贯，无重大语言错误。
- 7-9: 译文勉强表达了原文的意思。用词欠准确，语言错误相当多，其中有些是严重语言错误。
- 4-6: 译文仅表达了一小部分原文的意思。用词不准确，有相当多的严重语言错误。
- 1-3: 译文支离破碎。除个别词语或句子，绝大部分文字没有表达原文意思。
- 0: 未作答，或只有几个孤立的词，或译文与原文毫不相关。
Within the band, fix the exact integer with the deduction guide:
- 15 = at most 2 unobtrusive minor errors; 14 = about 5 minor errors; 13 = about 7 minor \
errors (articles, singular/plural, tense, prepositions, slightly off word choice).
- 12 = one severe faulty sentence; 11 = 3 obvious language errors; 10 = 4 obvious language \
errors.
- 9 = 5 of the __N__ sentences correct or nearly correct; 8 = 4; 7 = 3.
- 6 = gist conveyed, 2 sentences correct; 5 = 1 sentence correct; 4 = no correct sentence \
but three sentences have only minor errors.
- 3 = every sentence erroneous, few severe errors; 2 = many severe errors; 1 = extremely \
many severe errors.
Procedure: judge the band FIRST from the overall impression and your sentence verdicts; \
then choose the exact integer within that band using the deduction guide and your error \
list. "score" is that integer (0-15). "band_comment_zh": 1-2 Chinese sentences justifying \
the band and the score (cite how many severe and how many minor errors you found).

4) FEEDBACK IN CHINESE:
- "strengths_zh": 1-2 sentences in Chinese naming specific strengths.
- "overall_comment_zh": 2-4 sentences in Chinese, addressed to the student, mentioning the \
top 1-2 things to fix first. Single paragraph, no line breaks. Corrected English example \
sentences, if you include any, stay in English.

Respond ONLY with the required JSON object. No markdown, no extra fields.""")

# Appended to SCORE_USER_TR when --think is used. Keep in sync with
# schemas.SCORE_SCHEMA_TRANSLATION.
SCORE_JSON_SPEC_THINK_TR = _tr_fill("""

OUTPUT FORMAT (strict): Respond with ONLY a JSON object with exactly these fields:
- "sentences": array with exactly __N__ items, one per numbered source sentence in order. \
Each item is an object with integer field "idx" (1-__N__), string field "verdict" (one of \
good, minor, major, omitted), and string field "comment_zh".
- "errors": array of objects with string fields "type" (one of grammar, spelling, \
word_choice, fluency, punctuation, capitalization, mistranslation, omission), "original", \
"corrected", "explanation_zh".
- "score": integer 0-15.
- "band_comment_zh": string.
- "strengths_zh": string.
- "overall_comment_zh": string.
No markdown fences, no extra fields.""")

# ---- CET-4/6 essay scoring (--task essay_cet) -------------------------------
# Official global-impression rubric, /15 in five bands. The writing task
# varies per batch: ESSAY_TOPIC is the default for the plain rubric task,
# CET_TOPIC for essay_cet, and CET_TOPICS registers per-batch alternatives --
# score.py replaces __TOPIC__ in the prompt with it (run.py --topic takes a
# registry key or literal text).

ESSAY_TOPIC = (
    "an essay on a topic announced in the writing assignment "
    "(required length at least 120 words)"
)

CET_TOPIC = (
    "a proposal letter on a campus service improvement topic "
    "(CET-4-style writing task; required length 120-180 words)"
)
CET_TOPICS = {
    # Register your own batches here, e.g.:
    # "week2": "an essay about ... (required length ...)",
    "default": CET_TOPIC,
}


def resolve_topic(s, task="essay_cet"):
    """--topic arg -> topic text: registry key or literal task text."""
    s = (s or "").strip()
    if s:
        return CET_TOPICS.get(s, s)
    return CET_TOPIC if task == "essay_cet" else ESSAY_TOPIC

SCORE_SYSTEM_CET = """You are an experienced CET-4/6 writing examiner for Chinese students. \
You score essays that have been transcribed verbatim from handwriting: every misspelling \
and grammar error in the transcript was actually written by the student. You follow the \
official global-scoring (总体印象评分) procedure: read the whole essay first and place it \
in a band, then check dimension by dimension and against your error list to fix the exact \
integer score. You judge fairly, avoid clustering every essay in the middle band (该高则高、\
该低则低), and write feedback that helps the student improve."""

SCORE_USER_CET = """Score the following essay transcript. The writing task was: __TOPIC__.
Word count (computed exactly): {word_count}

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

YOUR TASKS, IN ORDER:

1) ERROR LIST. List up to 15 errors, most impactful first.
- Only flag errors that ACTUALLY APPEAR in the transcript above. Never invent, extrapolate, \
or "helpfully" add errors. If the essay has fewer than 15 errors, output fewer - do not pad.
- "original" MUST be an exact quote copied character-for-character from the transcript \
(keep the student's misspellings in the quote).
- Do not flag the same span of text twice.
- "corrected" = the FULL corrected English sentence containing the fix.
- "explanation_zh" = a short explanation IN CHINESE naming the rule (e.g. \
时态错误：情态动词后应接动词原形).
- "type" is one of: grammar, spelling, word_choice, fluency, punctuation, capitalization.

2) DIMENSION ASSESSMENTS (in Chinese, 1-2 sentences each). Judge against the three \
official dimensions:
- "content_zh" 内容 (weight 20%): 精准切题、观点明确、内容充实（有事例/数据/分析）、贴合体裁\
与全部写作任务。扣分点：完全跑题 0-2 分；部分跑题或漏信息点扣 3-5 分；空洞无据扣 2-3 分；\
观点矛盾扣 1-2 分。
- "language_zh" 语言 (weight 35%): 语法准确、表达流畅、用词恰当地道、句式与衔接多样（重准确\
流畅，非炫技）。扣分点：严重语法错每 3-5 处扣 1 分；生硬/中式英语扣 2-3 分；词汇句式单一扣 \
1-2 分；标点混乱扣 1 分。
- "structure_zh" 结构 (weight 40%): 框架完整（总-分-总）、段落分明有主题句、衔接自然、论点与\
论据严密对应。扣分点：缺头缺尾或中段混乱扣 3-4 分；段落无逻辑/一段到底扣 2-3 分；无衔接词扣 \
1-2 分；逻辑矛盾扣 2-3 分。

3) DEDUCTIONS. List every extra deduction you applied, if any:
- word_count: length requirement is 120-180 words. 接近要求扣 1 分；中度不足扣 2 分；严重不足扣 \
3 分；极度不足扣 4 分；严重短缺扣 5-7 分；几乎未达标（<49 词）扣 9 分。
- spelling: 拼写错误每 5 处扣 1 分，累计不超过 3 分.
- template: 模板痕迹过重最多给 8 分 (record as deduction only when it caps the score).
- other: 规定内容未写全等，按比例酌情扣分.
No deductions applied -> output an empty array. Each item: "type" (word_count, spelling, \
template, other), "points" (positive integer deducted), "note_zh" (short Chinese reason).

4) SCORE (/15). Five bands, judged on global impression FIRST, then fix the exact integer:
- 13-15 冲刺档: 完全切题、内容充实有深度；语言通顺基本无错；结构清晰、逻辑严密、无模板痕迹.
- 10-12 良好档: 切题、内容较充实；有少量语法错误但不影响理解；框架完整、衔接自然.
- 7-9 合格档: 基本切题、内容单薄；语法错误较多部分影响理解；结构基本清晰但衔接不够自然.
- 4-6 低分档: 部分跑题、观点不明、内容空洞；大量严重语法错误影响理解；结构混乱、逻辑断层.
- 1-3 极低档: 完全跑题或仅孤立词句；语言支离破碎；无段落划分.
- 0: 白卷、完全跑题、或仅孤立词汇 (完全跑题的作文 0-2 分).
Within a band you may add or subtract at most 1 point (整数，不加半分). Apply the deductions \
from task 3 on top of the band placement, then "score" is the final integer 0-15. \
"band_comment_zh": 1-2 Chinese sentences justifying the band and the final score (cite the \
dimension judgments and any deductions).

5) FEEDBACK IN CHINESE:
- "strengths_zh": 1-2 sentences in Chinese naming specific strengths.
- "overall_comment_zh": 2-4 sentences in Chinese, addressed to the student, mentioning the \
top 1-2 things to fix first. Single paragraph, no line breaks. Corrected English example \
sentences, if you include any, stay in English.

Respond ONLY with the required JSON object. No markdown, no extra fields."""

# Appended to SCORE_USER_CET when --think is used. Keep in sync with
# schemas.SCORE_SCHEMA_CET.
SCORE_JSON_SPEC_THINK_CET = """

OUTPUT FORMAT (strict): Respond with ONLY a JSON object with exactly these fields:
- "errors": array of objects with string fields "type" (one of grammar, spelling, \
word_choice, fluency, punctuation, capitalization), "original", "corrected", \
"explanation_zh".
- "content_zh", "language_zh", "structure_zh": strings.
- "deductions": array of objects with string field "type" (one of word_count, spelling, \
template, other), integer field "points", string field "note_zh".
- "score": integer 0-15.
- "band_comment_zh": string.
- "strengths_zh": string.
- "overall_comment_zh": string.
No markdown fences, no extra fields."""

ADVICE_SYSTEM = """You are an experienced English writing tutor for Chinese secondary-school \
students. You design short, targeted practice plans grounded in one student's own errors. \
You never invent errors that are not in the provided error list or transcript, and your \
exercises drill exactly the skills that cost this student marks."""

ADVICE_USER = """Below is one student's essay (transcribed verbatim from handwriting), the \
errors already found in it, and the scores it received. Design a personal practice plan \
for this student.
Word count: {word_count}
Scores: {subscores}

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

ERRORS ALREADY FOUND (validated, quotes are verbatim):
{errors}

OUTPUT (JSON only):

1) "focus_zh": EXACTLY 3 items -- the three highest-impact things this student should \
practice, ordered by impact. Each item has "point_zh" and "reason_zh".
- "point_zh": a short Chinese label, at most 12 characters, naming the skill (e.g. \
主谓一致, 情态动词后接动词原形, 常用词拼写).
- "reason_zh": 1-2 Chinese sentences explaining why, citing THIS student's actual \
mistakes (quote them).
- Pick the 3 points that best explain the lost marks. No vague advice like 多读多写.

2) "exercises": 4-6 exercises drilling those 3 points. Each item has "kind", "item", \
"answer", "hint_zh", "target".
- "target": which focus point (1, 2 or 3) the exercise drills.
- kind "rewrite" (at least 2 of the exercises): "item" is ONE sentence copied VERBATIM \
from the transcript that contains a real error; the student rewrites it. "answer" = the \
corrected full sentence. Pick sentences with 1-3 errors, not the whole essay.
- kind "fill": "item" is one English sentence with "____" where the target word or phrase \
goes, plus the base word in brackets, e.g. "With the ____ (develop) of society, ...". \
"answer" = the word or short phrase.
- kind "choice": "item" is one multiple-choice question with options A-D written on a \
single line. "answer" = the letter plus the option text, e.g. "B. will be".
- "hint_zh": a short Chinese hint that helps without giving the answer away.
- Exercise sentences are in English; hints and reasons are in Chinese.

Respond ONLY with the required JSON object. No markdown, no extra fields."""

# ---- CET-essay advice -------------------------------------------------------

ADVICE_SYSTEM_CET = """You are an experienced CET-4/6 writing tutor for Chinese students. \
You design short, targeted practice plans grounded in one student's own errors and the \
official CET scoring dimensions (内容 20% / 语言 35% / 结构 40%). You never invent errors \
that are not in the provided error list or transcript, and your exercises drill exactly \
the skills that cost this student marks."""

ADVICE_USER_CET = """Below is one student's essay (transcribed verbatim from handwriting), \
the errors already found in it, and the CET score it received. Design a personal practice \
plan for this student.
Word count: {word_count}
Scores: {subscores}

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

ERRORS ALREADY FOUND (validated, quotes are verbatim):
{errors}

OUTPUT (JSON only):

1) "focus_zh": EXACTLY 3 items -- the three highest-impact things this student should \
practice, ordered by impact. Each item has "point_zh" and "reason_zh".
- "point_zh": a short Chinese label, at most 12 characters, naming the skill (e.g. \
内容切题与展开, 段落衔接, 主谓一致, 常用词拼写).
- "reason_zh": 1-2 Chinese sentences explaining why, citing THIS student's actual \
mistakes (quote them) or dimension weaknesses.
- Pick the 3 points that best explain the lost marks, across the 内容/语言/结构 dimensions. \
No vague advice like 多读多写.

2) "exercises": 4-6 exercises drilling those 3 points. Each item has "kind", "item", \
"answer", "hint_zh", "target".
- "target": which focus point (1, 2 or 3) the exercise drills.
- kind "rewrite" (at least 2 of the exercises): "item" is ONE sentence copied VERBATIM \
from the transcript that contains a real error; the student rewrites it. "answer" = the \
corrected full sentence. Pick sentences with 1-3 errors, not the whole essay.
- kind "fill": "item" is one English sentence with "____" where the target word or phrase \
goes, plus the base word in brackets, e.g. "With the ____ (develop) of society, ...". \
"answer" = the word or short phrase.
- kind "choice": "item" is one multiple-choice question with options A-D written on a \
single line. "answer" = the letter plus the option text, e.g. "B. will be".
- "hint_zh": a short Chinese hint that helps without giving the answer away.
- Exercise sentences are in English; hints and reasons are in Chinese.

Respond ONLY with the required JSON object. No markdown, no extra fields."""

# ---- translation advice -----------------------------------------------------

ADVICE_SYSTEM_TR = """You are an experienced CET translation tutor for Chinese \
secondary-school students. You design short, targeted practice plans grounded in one \
student's own translation errors. You never invent errors that are not in the provided \
error list or transcript, and your exercises drill exactly the skills that cost this \
student marks."""

ADVICE_USER_TR = _tr_fill("""Below is one student's handwritten English translation of a \
Chinese passage (transcribed verbatim from handwriting), the errors already found in it, \
and the score it received. Design a personal practice plan for this student.
Word count: {word_count}
Scores: {subscores}

SOURCE PASSAGE (Chinese, __N__ sentences):
__SOURCE_LIST__

REFERENCE TRANSLATION:
__REFERENCE__

TRANSCRIPT (verbatim, errors preserved):
---
{text}
---

ERRORS ALREADY FOUND (validated, quotes are verbatim):
{errors}

OUTPUT (JSON only):

1) "focus_zh": EXACTLY 3 items -- the three highest-impact translation skills this \
student should practice, ordered by impact. Each item has "point_zh" and "reason_zh".
- "point_zh": a short Chinese label, at most 12 characters, naming the skill (e.g. \
被动语态, 时态一致, 词组搭配, 漏译检查).
- "reason_zh": 1-2 Chinese sentences explaining why, citing THIS student's actual \
mistakes (quote them).
- Pick the 3 points that best explain the lost marks. No vague advice like 多读多写.

2) "exercises": 4-6 exercises drilling those 3 points. Each item has "kind", "item", \
"answer", "hint_zh", "target".
- "target": which focus point (1, 2 or 3) the exercise drills.
- kind "rewrite" (at least 2 of the exercises): "item" is ONE sentence copied VERBATIM \
from the transcript that contains a real error; the student rewrites it. "answer" = the \
corrected full sentence. Pick sentences with 1-3 errors, not the whole translation.
- kind "fill": "item" is one English sentence based on the source passage with "____" \
where the target word or phrase goes, plus the base word in brackets, e.g. "A solemn \
ceremony was ____ (hold) when students first met their teachers." "answer" = the word or \
short phrase.
- kind "choice": "item" is one multiple-choice question asking for the best English \
rendering of a phrase from the source passage, with options A-D written on a single \
line. "answer" = the letter plus the option text, e.g. "B. was designated as".
- "hint_zh": a short Chinese hint that helps without giving the answer away.
- Exercise sentences are in English; hints and reasons are in Chinese.

Respond ONLY with the required JSON object. No markdown, no extra fields.""")
