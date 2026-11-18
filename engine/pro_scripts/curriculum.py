"""Course glossary: legal, medical and symptom terms from the reporter's own course vocabulary lists.

Ingests, manages, and matches the terms so they can prime the recognizer and be found in case papers.
The compiled list (`data/curriculum_glossary.json`), and the name of the course it came from, live only on this
PC: the file is git-ignored and nothing about the course is in the repository.  The course name shown in the app
is read from that local file.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(_DIR, "data")
GLOSSARY_PATH = os.path.join(DATA_DIR, "curriculum_glossary.json")
DEFAULT_VOICE_WRITING_DIR = os.path.abspath(
    os.path.join(_DIR, "..", "..", "..", "VOICE WRITING")
)


def load_curriculum() -> Dict[str, Any]:
    """Load the compiled curriculum glossary from disk."""
    if not os.path.exists(GLOSSARY_PATH):
        return {
            "version": 1,
            "institution": "",
            "program": "",
            "total_entries": 0,
            "entries": [],
        }
    try:
        with open(GLOSSARY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "version": 1,
            "institution": "",
            "program": "",
            "total_entries": 0,
            "entries": [],
        }


def get_all_terms() -> List[Dict[str, Any]]:
    """Return all entries as a list of dicts."""
    return load_curriculum().get("entries", [])


def get_terms_by_category(category: str) -> List[Dict[str, Any]]:
    """Return entries filtered by category ('legal', 'symptom', 'medical_affix')."""
    return [e for e in get_all_terms() if e.get("category") == category]


def get_term_names(category: Optional[str] = None) -> List[str]:
    """Return clean list of term names (e.g. for Whisper ASR prompt priming)."""
    entries = get_terms_by_category(category) if category else get_all_terms()
    names = []
    for e in entries:
        t = (e.get("term") or "").strip()
        if t and t not in names:
            names.append(t)
    return names


def find_matching_terms(text: str) -> List[Dict[str, Any]]:
    """Find curriculum terms present in a body of text (e.g. case papers or transcript)."""
    if not text:
        return []
    matches = []
    lower_text = text.lower()
    for entry in get_all_terms():
        term = entry.get("term", "").strip()
        if not term or len(term) < 3:
            continue
        # Word boundary match for the term
        pattern = r"\b" + re.escape(term.lower()) + r"\b"
        if re.search(pattern, lower_text):
            matches.append(entry)
    return matches


def sync_from_folder(folder_path: Optional[str] = None) -> Dict[str, Any]:
    """Re-scan curriculum PDFs from the given folder and update curriculum_glossary.json."""
    try:
        import pypdf
    except ImportError:
        return {"ok": False, "error": "pypdf library not available in app environment"}

    folder = folder_path or DEFAULT_VOICE_WRITING_DIR
    if not os.path.exists(folder):
        return {"ok": False, "error": f"Folder not found: {folder}"}

    output: List[Dict[str, Any]] = []
    processed_files: List[str] = []
    prev = load_curriculum()                     # keep the course name the local file already has
    source_label = " - ".join(x for x in (prev.get("institution"), prev.get("program")) if x) or "course glossary"

    for fn in sorted(os.listdir(folder)):
        if fn.lower().startswith("readme") or fn.startswith("."):
            continue
        if not (fn.endswith(".pdf") or fn.endswith(".txt") or fn.endswith(".md")):
            continue
        p = os.path.join(folder, fn)
        try:
            raw_text = ""
            if fn.endswith(".pdf"):
                reader = pypdf.PdfReader(p)
                for pg in reader.pages:
                    raw_text += (pg.extract_text() or "") + "\n"
            else:
                with open(p, "r", encoding="utf-8", errors="ignore") as tf:
                    raw_text = tf.read()

            category = "other"
            fn_low = fn.lower()
            if any(k in fn_low for k in ("legal", "law", "statute", "penal", "civil")):
                category = "legal"
            elif any(k in fn_low for k in ("symptom", "clinical", "pathology")):
                category = "symptom"
            elif any(k in fn_low for k in ("prefix", "suffix", "affix")):
                category = "medical_affix"
            elif any(k in fn_low for k in ("med", "anatomy", "surgical", "pharma")):
                category = "medical"
            elif any(k in fn_low for k in ("procedure", "ufm", "rule", "code")):
                category = "procedure"
            elif any(k in fn_low for k in ("brief", "drill", "speed")):
                category = "voice_brief"

            for line in raw_text.split("\n"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                term, defn = None, None
                if "/" in line:
                    parts = line.split("/", 1)
                    term = re.sub(r"^\d+[\.\)]\s*", "", parts[0].strip())
                    defn = parts[1].strip()
                elif ":" in line and not line.lower().startswith("description of") and not line.lower().startswith("source:"):
                    parts = line.split(":", 1)
                    term = re.sub(r"^\d+[\.\)]\s*", "", parts[0].strip())
                    defn = parts[1].strip()
                elif any(d in line for d in (" - ", " – ", " — ")):
                    for delim in (" — ", " – ", " - "):
                        if delim in line:
                            parts = line.split(delim, 1)
                            term = re.sub(r"^\d+[\.\)]\s*", "", parts[0].strip())
                            defn = parts[1].strip()
                            break

                if term and defn and 1 < len(term) < 60 and len(defn) > 2:
                    output.append({
                        "term": term,
                        "definition": defn,
                        "category": category,
                        "source": source_label,
                        "file": fn,
                    })
            processed_files.append(fn)
        except Exception as e:
            continue

    os.makedirs(DATA_DIR, exist_ok=True)
    res = {
        "version": 1,
        "institution": prev.get("institution", ""),
        "program": prev.get("program", ""),
        "total_entries": len(output),
        "files_scanned": processed_files,
        "entries": output,
    }
    with open(GLOSSARY_PATH, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)

    return {
        "ok": True,
        "total_entries": len(output),
        "files_scanned": processed_files,
        "categories": {
            c: sum(1 for x in output if x["category"] == c)
            for c in set(x["category"] for x in output)
        },
    }
