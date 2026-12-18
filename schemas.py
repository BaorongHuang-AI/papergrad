"""JSON schemas for Ollama structured outputs (the `format` parameter).

Note: Ollama's grammar engine enforces type/enum/required/items but NOT
numeric ranges or maxItems -- subscore bounds and the 15-error cap are
validated in code (see score.py).
"""

ERROR_TYPES = [
    "grammar",
    "spelling",
    "word_choice",
    "fluency",
    "punctuation",
    "capitalization",
]

# Translation task (--task translation): the 6 essay types plus
# mistranslation (renders the source wrongly) and omission (drops source
# content from an otherwise-translated sentence).
TR_ERROR_TYPES = ERROR_TYPES + ["mistranslation", "omission"]
TR_VERDICTS = ["good", "minor", "major", "omitted"]

# CET-essay task (--task essay_cet): official /15 global-scoring rubric.
# Deduction categories from 四六级作文评分标准速览.docx.
CET_DEDUCTION_TYPES = ["word_count", "spelling", "template", "other"]

EXERCISE_KINDS = ["rewrite", "fill", "choice"]

OCR_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "description": "Handwritten Chinese name; empty string if not found",
        },
        "student_id": {
            "type": "string",
            "description": "Student ID, digits only; empty string if not found",
        },
        "text": {
            "type": "string",
            "description": "Verbatim transcription of the student's final visible handwritten English text",
        },
        "blank_page": {"type": "boolean"},
        "notes": {"type": "string"},
    },
    "required": ["name", "student_id", "text", "blank_page", "notes"],
}

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "subscores": {
            "type": "object",
            "properties": {
                "content": {"type": "integer"},
                "organization": {"type": "integer"},
                "language_accuracy": {"type": "integer"},
                "vocabulary_fluency": {"type": "integer"},
            },
            "required": [
                "content",
                "organization",
                "language_accuracy",
                "vocabulary_fluency",
            ],
        },
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ERROR_TYPES},
                    "original": {"type": "string"},
                    "corrected": {"type": "string"},
                    "explanation_zh": {"type": "string"},
                },
                "required": ["type", "original", "corrected", "explanation_zh"],
            },
        },
        "strengths_zh": {"type": "string"},
        "overall_comment_zh": {"type": "string"},
    },
    "required": ["subscores", "errors", "strengths_zh", "overall_comment_zh"],
}

# Translation task: per-source-sentence verdicts + errors + single 0-15 score.
# Keep in sync with prompts.SCORE_JSON_SPEC_THINK_TR.
SCORE_SCHEMA_TRANSLATION = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idx": {
                        "type": "integer",
                        "description": "source sentence number, 1..6",
                    },
                    "verdict": {"type": "string", "enum": TR_VERDICTS},
                    "comment_zh": {"type": "string"},
                },
                "required": ["idx", "verdict", "comment_zh"],
            },
        },
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": TR_ERROR_TYPES},
                    "original": {"type": "string"},
                    "corrected": {"type": "string"},
                    "explanation_zh": {"type": "string"},
                },
                "required": ["type", "original", "corrected", "explanation_zh"],
            },
        },
        "score": {"type": "integer"},
        "band_comment_zh": {"type": "string"},
        "strengths_zh": {"type": "string"},
        "overall_comment_zh": {"type": "string"},
    },
    "required": ["sentences", "errors", "score", "band_comment_zh",
                 "strengths_zh", "overall_comment_zh"],
}

# CET-essay task: dimension assessments + deductions + single 0-15 score.
# Keep in sync with prompts.SCORE_JSON_SPEC_THINK_CET.
SCORE_SCHEMA_CET = {
    "type": "object",
    "properties": {
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ERROR_TYPES},
                    "original": {"type": "string"},
                    "corrected": {"type": "string"},
                    "explanation_zh": {"type": "string"},
                },
                "required": ["type", "original", "corrected", "explanation_zh"],
            },
        },
        "content_zh": {"type": "string"},
        "language_zh": {"type": "string"},
        "structure_zh": {"type": "string"},
        "deductions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": CET_DEDUCTION_TYPES},
                    "points": {"type": "integer"},
                    "note_zh": {"type": "string"},
                },
                "required": ["type", "points", "note_zh"],
            },
        },
        "score": {"type": "integer"},
        "band_comment_zh": {"type": "string"},
        "strengths_zh": {"type": "string"},
        "overall_comment_zh": {"type": "string"},
    },
    "required": ["errors", "content_zh", "language_zh", "structure_zh",
                 "deductions", "score", "band_comment_zh", "strengths_zh",
                 "overall_comment_zh"],
}

ADVICE_SCHEMA = {
    "type": "object",
    "properties": {
        "focus_zh": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "point_zh": {
                        "type": "string",
                        "description": "Short Chinese skill label, <=12 chars",
                    },
                    "reason_zh": {"type": "string"},
                },
                "required": ["point_zh", "reason_zh"],
            },
        },
        "exercises": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": EXERCISE_KINDS},
                    "item": {"type": "string"},
                    "answer": {"type": "string"},
                    "hint_zh": {"type": "string"},
                    "target": {
                        "type": "integer",
                        "description": "which focus point (1-3) this drills",
                    },
                },
                "required": ["kind", "item", "answer", "hint_zh", "target"],
            },
        },
    },
    "required": ["focus_zh", "exercises"],
}
