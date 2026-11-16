"""Part files: the drafted transcript the builder prints.  They stay the source of truth, so the
command-line pipeline keeps working on any job the app touches.

Line ids are "<file>:<line number>" (the pipeline's own convention).  They shift when a line is
inserted or removed, so every write here returns an old-id -> new-id map.
"""
import glob
import hashlib
import os
import re

LINE_RE = re.compile(r"^([A-Za-z0-9+]+):\s?(.*)$")
# codes that are spoken turns (everything else is structure: headings, marks, exhibits...)
STRUCTURE = {"X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+"}
PROTECTED = ("uh-huh", "uh-uh", "huh-uh", "mm-hmm", "um-hum", "mm-mm", "unh-unh")


def part_files(parts_dir):
    return sorted(glob.glob(os.path.join(parts_dir, "part*.txt")))


def read_file_lines(path):
    """Lines exactly as stored (no trailing newline handling surprises)."""
    text = open(path, encoding="utf-8-sig").read()
    return text.split("\n")


def parse(raw):
    raw = raw.rstrip("\r")
    if not raw.strip() or raw.startswith("//"):
        return None
    m = LINE_RE.match(raw)
    if not m:
        return None
    return m.group(1), m.group(2)


def read_parts(parts_dir):
    """Every non-empty, non-comment line: {id, file, line, raw, code, text}."""
    out = []
    for path in part_files(parts_dir):
        fn = os.path.basename(path)
        for ln, raw in enumerate(read_file_lines(path), 1):
            p = parse(raw)
            if p is None:
                continue
            out.append({"id": "%s:%d" % (fn, ln), "file": fn, "line": ln, "raw": raw.rstrip("\r"),
                        "code": p[0], "text": p[1]})
    return out


def parts_hash(parts_dir):
    """One hash for the whole draft: changes whenever any part file changes."""
    h = hashlib.sha256()
    for path in part_files(parts_dir):
        h.update(os.path.basename(path).encode())
        h.update(b"\0")
        h.update(open(path, "rb").read())
        h.update(b"\0")
    return h.hexdigest()


def protected_tokens(text):
    t = text.lower().replace("’", "'")
    return sorted(m.group(0) for p in PROTECTED for m in re.finditer(r"(?<![a-z-])%s(?![a-z-])" % re.escape(p), t))


def split_id(line_id):
    fn, ln = line_id.rsplit(":", 1)
    return fn, int(ln)
