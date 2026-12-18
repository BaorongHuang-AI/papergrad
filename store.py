"""JSONL checkpoint store: append-only writes, last-record-wins reads, compaction.

Records are keyed by (pdf stem, 1-based page number); every record carries its
own key in the "pdf" and "page" fields.
"""

import json
import os
from pathlib import Path


def load(path):
    """Return {(pdf, page): record}, keeping the LAST record per key."""
    records = {}
    path = Path(path)
    if not path.exists():
        return records
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue  # torn write from a killed run; superseded anyway if fixed
            records[(rec["pdf"], rec["page"])] = rec
    return records


def append(path, record):
    """Append one record, flushing to disk so a Ctrl-C loses nothing."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def compact(path, records):
    """Rewrite the file with one (latest) record per key."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in records.values():
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
