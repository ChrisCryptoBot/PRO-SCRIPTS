"""Smart local speaker identification, spelled-word resolution, and legal transcript cleanup.

Runs 100% locally with zero external API keys. Turns raw diarized turns (``Speaker A:``,
``UNIDENTIFIED SPEAKER:`` / ``U:``, or ASR segments) into a clean transcript with real speaker
labels (``THE REPORTER:``, ``MR. DELANEY:``, ``MS. OKAFOR:``, ``THE WITNESS:``, etc.) and
resolves spelled-out proper nouns and common legal/courtroom ASR errors.
"""
from __future__ import annotations

import datetime as _dt
import glob
import io
import json
import os
import re
from collections import Counter

from . import audit, items as items_mod
from .parts import parts_hash, read_parts
from .rules_engine import DEFAULT_PROCEEDING_TYPE, get_proceeding_rule, normalize_punctuation
from .store import JobFiles, append_jsonl, atomic_write_text, now_iso, read_json, write_json

BUILTIN_LABELS = {
    "C": "THE COURT:",
    "W": "THE WITNESS:",
    "D": "THE DEFENDANT:",
    "U": "UNIDENTIFIED SPEAKER:",
    "K": "THE CLERK:",
    "R": "THE REPORTER:",
    "BF": "THE BAILIFF:",
    "V": "VENIREPERSON:",
}

RESERVED_CODES = set(BUILTIN_LABELS.keys()) | {
    "Q", "A", "X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+",
}

# Match common raw speaker lines such as:
#   Speaker A:  text
#   SPEAKER 1: text
#   MS. OKAFOR: text
#   R: text
RAW_SPEAKER_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 .,'_-]{0,40}):\s+(.*)$")
# Same-line mid-text interruption? No, line-by-line standard.

SPELLING_SEQ_RE = re.compile(
    r"(?<![A-Za-z])([A-Za-z](?:[,\s]+(?=[A-Za-z](?:[,\s]|$|[?.,!]))[A-Za-z]){2,})(?=[?.,!\s]|$)"
)

EXPLICIT_LINE_SKIP = {"X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}


def _edit_distance(a: str, b: str) -> int:
    a, b = a.lower(), b.lower()
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def _phonetic_key(word: str) -> str:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    # Light phonetic normalization for legal/proper name fuzzy matching
    w = re.sub(r"^(?:ph|f)", "f", w)
    w = re.sub(r"ck|q|k|c(?=[aou])", "k", w)
    w = w.replace("sh", "s").replace("ch", "s").replace("z", "s")
    w = w.replace("y", "i")
    w = re.sub(r"(.)\1+", r"\1", w)
    return w


def extract_text_from_upload(filename: str, data: bytes) -> str:
    """Extract clean plain text lines from .txt, .docx, .rtf, or .srt uploads."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".docx":
        import docx as _docx
        doc = _docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs if p.text is not None)
    if ext == ".rtf":
        raw = data.decode("cp1252", errors="replace")
        # Convert RTF line breaks/paragraphs & decode hex / unicode escapes before stripping control words
        s = re.sub(r"\\(?:par|line)\b[ ]?", "\n", raw)
        s = re.sub(r"\\tab\b[ ]?", " ", s)
        s = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", errors="replace"), s)
        s = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) & 0xFFFF), s)
        # Drop destination groups (fonttbl, colortbl, stylesheet, info, etc.)
        s = re.sub(r"\{\\\*[^}]*\}", "", s)
        for grp in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "object"):
            s = re.sub(rf"\{{\\{grp}\b[^{{}}]*(?:\{{[^{{}}]*\}}[^{{}}]*)*\}}", "", s)
        s = re.sub(r"\\[a-zA-Z]+-?\d*[ ]?", "", s)
        s = s.replace("{", "").replace("}", "")
        lines = [ln.strip() for ln in s.splitlines()]
        return "\n".join(ln for ln in lines if ln)
    if ext == ".srt":
        raw = data.decode("utf-8-sig", errors="replace")
        out_lines: list[str] = []
        tc_re = re.compile(r"^\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}")
        for line in raw.splitlines():
            s = line.strip()
            if not s or re.fullmatch(r"\d+", s) or tc_re.match(s):
                continue
            s = re.sub(r"<[^>]+>", "", s).strip()
            if s:
                out_lines.append(s)
        return "\n".join(out_lines)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_raw_transcript(raw_text: str, existing_labels: dict | None = None) -> list[dict]:
    """Parse AutoScript TXT, plain speaker TXT, DOCX/RTF/SRT text, or Q/A drafts into [{speaker, text}]."""
    lab_map = dict(BUILTIN_LABELS)
    if existing_labels:
        lab_map.update(existing_labels)

    turns: list[dict] = []
    qa_dot_re = re.compile(r"^\s*([QA])(?:\.|\:)\s+(.*)$")
    ts_prefix_re = re.compile(r"^\s*(?:\[\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\]|\(\d{1,2}:\d{2}(?::\d{2})?\))\s*")
    for raw in raw_text.splitlines():
        line = ts_prefix_re.sub("", raw.rstrip("\r"))
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        m_qa = qa_dot_re.match(line)
        if m_qa:
            txt = re.sub(r"\s+", " ", m_qa.group(2)).strip()
            if txt:
                turns.append({"speaker": m_qa.group(1).upper(), "text": txt})
            continue
        m = RAW_SPEAKER_RE.match(line)
        if m:
            raw_spk = re.sub(r"\s+", " ", m.group(1)).strip()
            txt = re.sub(r"\s+", " ", m.group(2)).strip()
            upper_code = raw_spk.upper()
            if upper_code in EXPLICIT_LINE_SKIP:
                continue
            if upper_code in ("Q", "A"):
                if txt:
                    turns.append({"speaker": upper_code, "text": txt})
                continue
            if upper_code in lab_map:
                spk_name = lab_map[upper_code].rstrip(":").strip()
                raw_spk = "U" if upper_code == "U" else spk_name
            if txt:
                turns.append({"speaker": raw_spk, "text": txt})
        elif turns:
            turns[-1]["text"] = (turns[-1]["text"] + " " + re.sub(r"\s+", " ", line).strip()).strip()
        else:
            cleaned = re.sub(r"\s+", " ", line).strip()
            if cleaned:
                turns.append({"speaker": "U", "text": cleaned})
    return turns


def looks_like_transcript(raw_text: str) -> bool:
    """True when an uploaded text file appears to be a multi-turn transcript rather than a word list."""
    hits = 0
    qa_dot_re = re.compile(r"^\s*([QA])(?:\.|\:)\s+\S")
    ts_prefix_re = re.compile(r"^\s*(?:\[\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\]|\(\d{1,2}:\d{2}(?::\d{2})?\))\s*")
    for line in raw_text.splitlines()[:120]:
        cleaned = ts_prefix_re.sub("", line)
        if RAW_SPEAKER_RE.match(cleaned) or qa_dot_re.match(cleaned):
            hits += 1
            if hits >= 2:
                return True
    return False


_UNIT_WORDS = {"zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
               "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
               "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS_WORDS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_NUM_WORD = "|".join(sorted(list(_UNIT_WORDS) + list(_TENS_WORDS) + ["hundred", "thousand"], key=len, reverse=True))
# an identifier (ZIP code, CSR/bar/license number) read out as words: "seventy-five thousand ninety-eight"
_IDENT_RE = re.compile(
    r"\b((?:zip(?:\s+code)?|csr(?:\s+number)?|license(?:\s+number)?|bar(?:\s+number)?|sbot(?:\s+number)?|badge(?:\s+number)?)"
    r"(?:\s+(?:is|was|number))?[:,]?\s+)"
    r"((?:(?:" + _NUM_WORD + r"|and)(?:[\s-]+|\b))+)", re.I)


def _words_to_int(tokens: list[str]) -> int | None:
    """'seventy five thousand ninety eight' -> 75098; None when it is not a plain spoken number."""
    total = cur = 0
    seen = False
    for tk in tokens:
        if tk == "and":
            continue
        if tk in _UNIT_WORDS:
            cur += _UNIT_WORDS[tk]
        elif tk in _TENS_WORDS:
            cur += _TENS_WORDS[tk]
        elif tk == "hundred":
            cur = (cur or 1) * 100
        elif tk == "thousand":
            total += (cur or 1) * 1000
            cur = 0
        else:
            return None
        seen = True
    return total + cur if seen else None


def spoken_identifiers_to_digits(t: str) -> str:
    """A ZIP code or CSR/bar/license number is written in digits, never as words.  The recognizer often
    renders a spoken zero as "thousand" ("seventy-five thousand ninety-eight" for 75098), which must never
    reach a transcript.  Digit-by-digit speech ("seven five zero nine eight") is joined; a ZIP code is
    zero-padded to five digits."""
    def repl(m):
        head, words = m.group(1), m.group(2)
        toks = [w for w in re.split(r"[\s-]+", words.strip().lower()) if w]
        if not toks:
            return m.group(0)
        is_zip = head.lower().lstrip().startswith("zip")
        if all(w in _UNIT_WORDS and _UNIT_WORDS[w] <= 9 for w in toks):            # digit by digit
            digits = "".join(str(_UNIT_WORDS[w]) for w in toks)
        else:
            n = _words_to_int(toks)
            if n is None:
                return m.group(0)
            digits = str(n)
        if is_zip:
            if len(digits) > 5:
                return m.group(0)
            digits = digits.zfill(5)
        trailing = " " if words.endswith(" ") else ""
        return head + digits + trailing
    return _IDENT_RE.sub(repl, t)


_HOUR_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d{1,2})"
_CLOCK_RE = re.compile(
    r"\b(" + _HOUR_WORD + r"):(?:(?:zero|oh)[\s-]+(one|two|three|four|five|six|seven|eight|nine)|"
    r"(zero|oh)[\s-]+(zero|oh)|((?:twenty|thirty|forty|fifty)(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?)|"
    r"(ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)|(\d{2}))"
    r"(?:\s*([ap])\.?\s?m\.?)?", re.I)


def spoken_clock_times(t: str) -> str:
    """'ten:zero one am' -> '10:01 a.m.' (a clock time is written in figures, with a.m./p.m.)."""
    def hour(w):
        w = w.lower()
        return int(w) if w.isdigit() else _UNIT_WORDS.get(w)

    def repl(m):
        h = hour(m.group(1))
        if h is None or not (1 <= h <= 12):
            return m.group(0)
        if m.group(2):
            mm = "0%d" % _UNIT_WORDS[m.group(2).lower()]
        elif m.group(3) and m.group(4):
            mm = "00"
        elif m.group(5):
            parts = [w for w in re.split(r"[\s-]+", m.group(5).lower()) if w]
            n = sum(_TENS_WORDS.get(w, 0) + _UNIT_WORDS.get(w, 0) for w in parts)
            mm = "%02d" % n
        elif m.group(6):
            mm = "%02d" % _UNIT_WORDS[m.group(6).lower()]
        else:
            mm = m.group(7)
        out = "%d:%s" % (h, mm)
        if m.group(8):
            out += " %s.m." % m.group(8).lower()
        return out
    return _CLOCK_RE.sub(repl, t)


_DOB_CUE = re.compile(r"\b(?:date\s+of\s+birth|birth\s*date|birthday|born|d\.?\s?o\.?\s?b\.?)\b", re.I)


def clean_legal_text(text: str, prev_text: str = "") -> str:
    """Fix common courtroom/deposition ASR glitches without altering substantive testimony."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return ""

    # (zero-guess rule: repeated leading "It. It. And." and a turn of only "It's. It's. It." are no longer deleted;
    # they are words the recognizer heard, and whether they were said is decided at the audio)

    t = re.sub(r"\bma['’]?,\s*am\b", "ma'am", t, flags=re.I)
    t = re.sub(r"\by['’]?\.\s*All\b", "y'all", t)
    t = re.sub(r"\by['’]\s+all\b", "y'all", t, flags=re.I)
    # (zero-guess rule: "for Planta" is left as heard; turning it into "for Plaintiff" was a guess)
    t = re.sub(
        r"\b(would|will|could)\s+council\s+(please|state|enter|proceed)\b",
        lambda m: f"{m.group(1)} counsel {m.group(2)}",
        t,
        flags=re.I,
    )
    t = re.sub(r"\bTarant\s+County\b", "Tarrant County", t, flags=re.I)
    t = re.sub(r"\bbank\s+of\s+America\b", "Bank of America", t)
    t = re.sub(r"\bSouth\s+Lake,\s*(?:TX|Texas)\b", "Southlake, Texas", t)
    t = re.sub(r"\bat\s+and\s+T\b\.?", "AT&T", t, flags=re.I)

    # Fix 4-digit squashed DOB like "1031, 1970" -> "10/31/1970" when valid MMDD
    def _fix_dob(m):
        mmdd, yr = m.group(1), m.group(2)
        mm, dd = int(mmdd[:2]), int(mmdd[2:])
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{mm:02d}/{dd:02d}/{yr}"
        return m.group(0)

    # only where a date of birth is being given (asked in this turn or the one before): "1215, 2019" in other talk
    # is a number and a year, and reading it as a date would change what was said
    if _DOB_CUE.search(t) or _DOB_CUE.search(prev_text or ""):
        t = re.sub(r"\b(\d{4}),\s*(19\d{2}|20\d{2})\b", _fix_dob, t)

    # (zero-guess rule: a number heard as "8,000, 546" is no longer squashed into "8546" because the turn mentions a
    # Social Security number; changing the value from context is a guess a person must make at the audio)

    # Identifiers and clock times are written in figures (handbook: "never 'thousand' where the digit is zero")
    t = spoken_identifiers_to_digits(t)
    t = spoken_clock_times(t)

    # Ensure single spacing cleanly preserved
    t = re.sub(r"\s+([,?!.])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


def _reconstruct_spelled_sequences(turns: list[dict], expected_names: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Format spelled-out letter sequences with hyphens (D-E-E), exactly as heard, and list the spelling candidates:
    a heard word close to a name spelled elsewhere, or a spelling one letter off the word beside it.  Candidates are
    for a person (review items); nothing in the text is changed because of them."""
    known_names: list[str] = []
    for n in expected_names or []:
        for tok in re.findall(r"[A-Za-z][A-Za-z'-]{1,}", str(n)):
            if tok not in known_names:
                known_names.append(tok)

    # Collect obvious named honorific mentions ("Mr. Delaney", "Ms. Whitlock", "Dr. Okonkwo")
    all_raw = " ".join(t["text"] for t in turns)
    for m in re.finditer(r"\b(?:Mr|Mrs|Ms|Dr)\.\s+([A-Z][a-z]{2,})\b", all_raw):
        w = m.group(1)
        if w not in known_names:
            known_names.append(w)

    candidates: list[dict] = []          # spelling differences for a person to decide (never applied here)

    for idx, turn in enumerate(turns):
        txt = turn["text"]
        prev_txt = turns[idx - 1]["text"] if idx > 0 else ""

        def _repl_spell(m: re.Match) -> str:
            # "D A N A, W H I T L O C K" is a first name and a last name, each spelled: keep them apart
            # ("D-A-N-A, W-H-I-T-L-O-C-K"), never one 12-letter word.  (A lone initial like "D, D E E" is not split.)
            groups = [g for g in re.split(r",\s*", m.group(1)) if g.strip()]
            if len(groups) >= 2 and all(len(re.findall(r"[A-Za-z]", g)) >= 3 for g in groups):
                return ", ".join(_spell_one(g, m) for g in groups)
            return _spell_one(m.group(1), m)

        def _spell_one(raw_seq: str, m: re.Match) -> str:
            letters = re.findall(r"[A-Za-z]", raw_seq)
            if len(letters) < 3:
                return raw_seq
            # Skip common acronyms/abbreviations like "U S A" only if all caps short? Keep if >= 3 and looks like spelling
            spelled_raw = "".join(letters).upper()
            # Filter false positives like "I am a" -> look for non-letter tokens only being single letters separated by punctuation/spaces
            tokens = re.findall(r"[A-Za-z]+", raw_seq)
            if any(len(tk) != 1 for tk in tokens):
                return raw_seq
            # Handle "D, D E E" (spoken initial followed by spelling out "D E E")
            prefix_head = ""
            if len(letters) >= 4 and letters[0].upper() == letters[1].upper() and re.match(r"^[A-Za-z],\s+[A-Za-z]\s+", raw_seq):
                prefix_head = f"{letters[0]}, "
                letters = letters[1:]

            # Skip common multi-word English accidental sequences like "I a"
            spelled_raw = "".join(letters).upper()
            if spelled_raw in {"I", "IA", "AM", "IN", "AT", "ON", "TO", "BY"}:
                return raw_seq
            # Avoid turning "at and T" etc. (that has "at" len 2, already filtered)
            # A word just before it (same or previous turn), or an expected name, that is ONE letter off the spelling
            # ("Whitlock. W H I T L A C K."): zero-guess rule, the letters stay exactly as heard and the difference
            # goes to a person (a spelling candidate).  Which one is right is decided at the audio, never here.
            before_slice = txt[: m.start()].strip()
            candidate_words = re.findall(r"[A-Za-z]{3,}", before_slice[-60:]) + re.findall(r"[A-Za-z]{3,}", prev_txt[-80:])
            near_word = None
            for cand in reversed(candidate_words):
                clow = cand.lower()
                if clow in {"spell", "name", "last", "first", "then", "and", "your", "that", "how", "yes"}:
                    continue
                if len(cand) == len(spelled_raw) and _edit_distance(cand, spelled_raw) <= 1:
                    near_word = cand.title()
                    break
            if not near_word:
                for kn in known_names:
                    if len(kn) == len(spelled_raw) and _edit_distance(kn, spelled_raw) <= 1:
                        near_word = kn.title()
                        break
            spelled_form = "-".join(spelled_raw)
            if near_word and near_word.upper() != spelled_raw:
                _add(candidates, {"kind": "spelling_vs_word", "heard": spelled_form, "near": near_word,
                                  "spelled": spelled_form,
                                  "reason": "spelled %s next to %s (one letter different)" % (spelled_form, near_word)})

            canonical = spelled_raw.title()                  # what was spelled, as heard
            if canonical.lower() not in {"and", "the", "for"}:
                if canonical not in known_names and len(canonical) >= 3:
                    known_names.append(canonical)
                # Also look for corrupted words in nearby window of the transcript matching this spelled word
                # e.g. PEMBERTON -> "pemberten", OKONKWO -> "Okonkwa"
                common_english = {
                    "then", "them", "they", "that", "this", "when", "with", "what", "were",
                    "been", "have", "from", "your", "would", "could", "there", "their",
                    "where", "here", "which", "these", "those", "hanson", "reason", "person",
                    "prison", "season", "lesson", "poison", "taking", "trying", "having",
                }
                for scan_turn in turns:
                    for w in re.findall(r"\b[A-Za-z]{6,}\b", scan_turn["text"]):
                        wlow = w.lower()
                        clow = canonical.lower()
                        if wlow == clow or wlow in common_english:
                            continue
                        if abs(len(wlow) - len(clow)) > 2:
                            continue
                        close = False
                        if len(clow) >= 7 and _edit_distance(wlow, clow) <= 3 and len(wlow) >= 6:
                            close = _phonetic_key(wlow)[:4] == _phonetic_key(clow)[:4] or wlow[1:6] in clow
                        elif len(clow) >= 5 and _edit_distance(wlow, clow) <= 1 and w[0].isupper():
                            close = True
                        if close:                        # never replaced: offered to a person (zero-guess rule)
                            _add(candidates, {"kind": "word_vs_spelling", "heard": w, "near": canonical,
                                              "spelled": spelled_form,
                                              "reason": "spelled elsewhere as %s" % spelled_form})

            # Format cleanly as "D-E-E" / "P-O-I-N-D-E-X-T-E-R" (the letters as heard)
            return prefix_head + spelled_form

        turn["text"] = SPELLING_SEQ_RE.sub(_repl_spell, txt)

    return turns, candidates


def _pair(c):
    return frozenset(re.sub(r"[^a-z]", "", s.lower()) for s in (c["heard"], c["near"]))


def _add(candidates, c):
    # one difference is one candidate, whichever side it was found from ("Whitlock" beside W-H-I-T-L-A-C-K)
    if not any(_pair(x) == _pair(c) for x in candidates):
        candidates.append(c)


def resolve_spelled_words(turns: list[dict], expected_names: list[str] | None = None,
                          candidates: list | None = None) -> list[dict]:
    """Format spelled names and apply format-only cleanup.  Spelling candidates (see
    `_reconstruct_spelled_sequences`) are appended to `candidates` when a list is given; they never change the text."""
    turns = [{"speaker": t["speaker"], "text": t["text"]} for t in turns]
    turns, found = _reconstruct_spelled_sequences(turns, expected_names=expected_names)
    if candidates is not None:
        candidates.extend(found)

    all_text = " ".join(t["text"] for t in turns)

    # Zero-guess rule (2026-11-19): a heard word is never swapped for another word from context.  The earlier
    # rewrites ("D. Ann" -> "Dee Ann" when D-E-E was spelled elsewhere; any word within a few letters of a name
    # spelled elsewhere replaced by it) changed what the recognizer heard without an audio check, so they are gone.
    # Name spellings are checked at the audio by the name check, which only ever proposes.
    for t in turns:
        # "Whitlock. W-H-I-T-L-O-C-K" -> "Whitlock, W-H-I-T-L-O-C-K" (a surname followed by its spelling)
        t["text"] = re.sub(r"\b([A-Z][a-z]{2,})\.\s+((?:[A-Z]-){2,}[A-Z])\b", r"\1, \2", t["text"])

    # 5) Also promote lowercase occurrences of expected_names if provided
    for raw_name in expected_names or []:
        name = str(raw_name).strip()
        if len(name) >= 3:
            pat = re.compile(r"\b" + re.escape(name.lower()) + r"\b")
            for t in turns:
                t["text"] = pat.sub(name, t["text"])

    # Final cleanup pass
    for idx, t in enumerate(turns):
        prev_txt = turns[idx - 1]["text"] if idx > 0 else ""
        t["text"] = clean_legal_text(t["text"], prev_text=prev_txt)

    return [t for t in turns if t["text"]]


def _pick_code(preferred: list[str], used: set[str]) -> str:
    for c in preferred:
        if c and c not in used and c not in RESERVED_CODES:
            return c
    for i in range(1, 99):
        c = f"S{i}"
        if c not in used and c not in RESERVED_CODES:
            return c
    return "SPK99"


def _infer_honorific(full_name: str, all_text: str) -> str:
    parts = [p for p in re.split(r"\s+", full_name.strip()) if p]
    if not parts:
        return "COUNSEL:"
    last = parts[-1].rstrip(".,")
    if re.search(rf"\bMs\.\s+{re.escape(last)}\b", all_text, re.I) or re.search(rf"\bMrs\.\s+{re.escape(last)}\b", all_text, re.I):
        return f"MS. {last.upper()}:"
    if re.search(rf"\bMr\.\s+{re.escape(last)}\b", all_text, re.I):
        return f"MR. {last.upper()}:"
    first = parts[0].lower()
    female_hints = {
        "denise", "marisol", "kathy", "katie", "elena", "sarah", "laura", "rachel",
        "rebecca", "jennifer", "jessica", "amanda", "emily", "hannah", "susan",
        "lisa", "mary", "patricia", "elizabeth", "diana", "natalie", "claire",
    }
    male_hints = {
        "cheyenne", "jordan", "david", "michael", "robert", "james", "john",
        "chris", "christopher", "matthew", "daniel", "mark", "paul", "steven",
        "kevin", "thomas", "charles", "joseph", "william", "richard",
    }
    if first in female_hints:
        return f"MS. {last.upper()}:"
    if first in male_hints:
        return f"MR. {last.upper()}:"
    return f"MR. {last.upper()}:"


def _format_sent_double_space(text: str) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    t = re.sub(r'([.?!]["\')]?) (?=["\'(]?[A-Z0-9])', r"\1  ", t)
    t = re.sub(r"\b(Mr|Mrs|Ms|Dr|Jr|Sr|St|Mt|vs)\.  (?=[A-Za-z0-9])", r"\1. ", t)
    t = re.sub(r"\b(No|Nos)\.  (?=\d)", r"\1. ", t)
    return t


def _ordinal(n: int) -> str:
    return "%d%s" % (n, "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def _date_line(hearing_date: str | None) -> str | None:
    try:
        d = _dt.date.fromisoformat(hearing_date or "")
    except (TypeError, ValueError):
        return None
    return "(%s %s, %d)" % (d.strftime("%B"), _ordinal(d.day), d.year)


def merge_stacked_turns(turns: list[dict]) -> list[dict]:
    """One speaker never appears twice in a row (handbook: no stacked Q's or A's, no stacked labels).
    A recognizer splits one speaker's answer at every breath; the pieces are one turn.  Turns of an
    unidentified speaker ("U") are left alone: they may be different people."""
    out: list[dict] = []
    for t in turns:
        if out and t["speaker"] == out[-1]["speaker"] and t["speaker"] not in ("U", "") and t["text"].strip():
            out[-1] = {"speaker": t["speaker"], "text": (out[-1]["text"].rstrip() + " " + t["text"].lstrip()).strip()}
        else:
            out.append(dict(t))
    return out


# --------------------------------------------------------------------------- court-hearing anchors (2026-11-19)
# On an undiarized first draft (every turn U:), only turns whose speaker is certain from the words are labeled, so the
# voice check learns the right voices.  Precision over recall: an ambiguous turn stays U.
_COURT_CUES = [re.compile(p, re.I) for p in (
    r"\b(?:the\s+)?next\s+(?:matter|case)\b",
    r"\bcalling\s+(?:cause|number|the\s+(?:case|matter))\b",
    r"\bcall(?:s|ing)?\s+(?:the\s+)?case\b",
    r"\bstate\s+of\s+texas\s+(?:v\.?|vs\.?|versus)\s",
    r"\b(?:we\s+are|we're|we'll\s+be|we\s+will\s+be|court\s+is|court\s+will\s+be|we\s+stand)\s+(?:in\s+)?(?:recess|adjourned)\b",
    r"\bstand\s+in\s+recess\b",
    r"\bobjection(?:'s|\s+is)\s+(?:sustained|overruled)\b",
    r"^\s*(?:sustained|overruled)[.!]",
    r"\b(?:motion|request|continuance|plea\s+agreement)\s+is\s+(?:granted|denied)\b",
    r"\bthe\s+court\s+(?:finds|accepts|grants|denies|will\s+(?:grant|deny|accept|reset|set))\b",
    r"\b(?:case|matter|this|it)\s+is\s+(?:reset|set|continued)\s+(?:to|for|until)\b",
    r"\b(?:we're|we\s+are|let's\s+go|go)\s+(?:back\s+)?(?:on|off)\s+the\s+record\b",
    r"\braise\s+your\s+right\s+hand\b",
    r"\bdo\s+you\s+solemnly\s+swear\b",
)]
_ADDRESSES_BENCH = re.compile(r"\byour\s+hono(?:u)?r\b|\bjudge\s*[,.?!]|^\s*(?:yes|no|thank\s+you|okay)?[,\s]*judge\b", re.I)
_TITLED = re.compile(r"\b(?:Mr|Ms|Mrs|Miss)\.?\s+([A-Z][a-zA-Z'\-]+)")
_OPENS_WITH_ADDRESS = re.compile(r"^\s*(?i:(?:okay|ok|all\s+right|alright|so|and|now|thank\s+you)[,.]?\s+){0,2}"
                                 r"(?:Mr|Ms|Mrs|Miss)\.?\s+([A-Z][a-zA-Z'\-]+)\b")
_RESPONDS = re.compile(r"^\s*(?:yes|yeah|yep|no|thank\s+you|thanks|good\s+(?:morning|afternoon)|your\s+hono(?:u)?r|"
                       r"judge|i\s+(?:can|do|am|think|believe|would|will|have)|we\s+(?:can|are|do|would|will))\b", re.I)


def counsel_context(expected_names, case_title, roster_labels, all_text):
    """{surname (lower): code or None} for the people who may be counsel: the expected names and the roster's titled
    labels, minus the defendant and anyone called as a witness.  A known roster code is reused."""
    witness = {m.group(1).split()[-1].lower() for m in re.finditer(
        r"\bcalls?\s+(?:(?:Mr|Ms|Mrs|Miss)\.?\s+)?([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+)?)", all_text or "")}
    m = re.search(r"\bv(?:s?\.|ersus)\s+([^,]+)", case_title or "", re.I)
    if m and m.group(1).split():
        witness.add(m.group(1).split()[-1].lower())
    out = {}
    for n in expected_names or []:
        parts = [p for p in re.findall(r"[A-Za-z'\-]+", n) if p.lower() not in ("mr", "ms", "mrs", "miss", "dr", "judge")]
        if parts and parts[-1].lower() not in witness:
            out.setdefault(parts[-1].lower(), None)
    for code, lab in (roster_labels or {}).items():
        mm = re.match(r"^\s*(?:MR|MS|MRS|MISS)\.?\s+([A-Za-z'\-]+):?\s*$", lab or "", re.I)
        if mm and mm.group(1).lower() not in witness:
            out[mm.group(1).lower()] = code
    return {"counsel": out, "codes": {}, "roster": dict(roster_labels or {})}


def _counsel_code(name, title, anchors, used_codes, custom_labels, speaker_names, all_text):
    """One code per person: the same surname always gets the same code (the roster's when it has one)."""
    surname = name.split()[-1]
    key = surname.lower()
    code = anchors["codes"].get(key) or anchors["counsel"].get(key)
    if not code:
        code = _pick_code([surname[0].upper(), surname[:2].upper(), "AT"], used_codes)
    used_codes.add(code)
    anchors["codes"][key] = code
    if code not in custom_labels:
        label = anchors["roster"].get(code) or ("%s. %s:" % (title.upper().rstrip("."), surname.upper()) if title
                                                else _infer_honorific(name, all_text))
        custom_labels[code] = label if label.endswith(":") else label + ":"
    if code not in speaker_names or len(name.split()) > len(speaker_names[code].split()):
        speaker_names[code] = name
    return code


def _court_anchor(txt, prev_txt, prev_code, anchors, used_codes, custom_labels, speaker_names, all_text):
    """The code for one undiarized court-hearing turn when its words make the speaker certain, else "U"."""
    m_app = re.search(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+(?i:for\s+(?:the\s+)?(?:Plaintiff|Defendant|State|"
                      r"Defense|Respondent|Petitioner|Defendant's))\b", txt)
    if m_app:                                                       # a self-introduction: "<Name> for the State"
        cand = re.sub(r"^(?:Then|And|So|Well|Yes|Okay|Ok|I|Am|Is|This|Hi|Hello|Morning|Good)\s+", "",
                      m_app.group(1).strip(), flags=re.I).strip()
        if cand and cand.split()[-1].lower() not in ("the", "here"):
            return _counsel_code(cand, None, anchors, used_codes, custom_labels, speaker_names, all_text)
    bench = bool(_ADDRESSES_BENCH.search(txt))
    if not bench:
        opens = _OPENS_WITH_ADDRESS.match(txt)
        if any(p.search(txt) for p in _COURT_CUES) or (opens and opens.group(1).lower() in anchors["counsel"]):
            speaker_names["C"] = speaker_names.get("C", "Judge")
            return "C"
    if prev_code == "C":                                            # the Court handed the floor to one named counsel
        named = {m.group(1).lower(): m for m in _TITLED.finditer(prev_txt) if m.group(1).lower() in anchors["counsel"]}
        if len(named) == 1 and (_RESPONDS.match(txt) or bench):
            key, m = next(iter(named.items()))
            if not any(t.group(1).lower() == key for t in _TITLED.finditer(txt)):
                title = re.match(r"(Mr|Ms|Mrs|Miss)", m.group(0)).group(1) + "."
                return _counsel_code(m.group(1), title, anchors, used_codes, custom_labels, speaker_names, all_text)
    return "U"


def _court_hearing(proceeding_type):
    return get_proceeding_rule(proceeding_type)["id"] not in ("oral_deposition", "euo")


def infer_speakers_and_labels(
    turns: list[dict],
    hearing_date: str | None = None,
    expected_names: list[str] | None = None,
    proceeding_type: str | None = None,
    roster_labels: dict[str, str] | None = None,
    case_title: str | None = None,
) -> tuple[list[str], dict[str, str], dict[str, str], dict[str, float] | None]:
    """Identify speaker roles and real names from spoken turns, emitting Pro Scripts part lines.

    Returns ``(part_lines, custom_labels, speaker_names, meta)``.
    """
    spelling_candidates: list[dict] = []           # for a person (review items); never applied to the text
    cleaned_turns = resolve_spelled_words(turns, expected_names=expected_names, candidates=spelling_candidates)
    if not cleaned_turns:
        return (["N:                   P-R-O-C-E-E-D-I-N-G-S:", "N:", "MARK: adjourn"], {}, {}, None)

    by_spk: dict[str, list[tuple[int, str]]] = {}
    for idx, t in enumerate(cleaned_turns):
        # Undiarized U: turns and direct Q:/A: turns must NOT be merged into generic speaker buckets
        if t["speaker"] in ("U", "Q", "A"):
            continue
        by_spk.setdefault(t["speaker"], []).append((idx, t["text"]))

    all_text = " ".join(t["text"] for t in cleaned_turns)

    code_for_spk: dict[str, str] = {}
    custom_labels: dict[str, str] = {}
    speaker_names: dict[str, str] = {}
    used_codes: set[str] = set()

    # Track already-named speakers if raw transcript already had real labels like MS. OKAFOR
    for spk in by_spk:
        up = spk.upper().rstrip(":")
        for bcode, blab in BUILTIN_LABELS.items():
            if up == blab.rstrip(":"):
                code_for_spk[spk] = bcode
                used_codes.add(bcode)
                break

    # Pass 1: Detect Court Reporter, Judge/Court, Videographer, System prompts
    for spk, entries in by_spk.items():
        if spk in code_for_spk:
            continue
        joined = " ".join(txt for _, txt in entries)
        if re.fullmatch(r"(?:Recording in progress\.?|Audio recording paused\.?)", joined.strip(), re.I):
            code = _pick_code(["SYS", "AU"], used_codes)
            code_for_spk[spk] = code
            custom_labels[code] = "AUDIO SYSTEM:"
            used_codes.add(code)
            continue

        if _court_hearing(proceeding_type) and any(
            re.search(pat, joined, re.I)
            for pat in (r"\b(?:we're|we are) (?:back )?(?:on|off) the record\b", r"\bsolemnly swear\b")
        ) and not re.search(r"\bcourt reporter\b|\bTexas CSR\b|\bCSR\s*\d+", joined, re.I):
            # in a court hearing these are the Court's words, not a reporter's (depositions keep the reporter cues)
            code_for_spk[spk] = "C"
            used_codes.add("C")
            speaker_names["C"] = "Judge"
            continue
        if any(
            re.search(pat, joined, re.I)
            for pat in (
                r"\bcourt reporter\b",
                r"\bTexas CSR\b",
                r"\bCSR\s*\d+",
                r"\badministered the oath\b",
                r"\bsolemnly swear or affirm\b",
                r"\bstate (?:their|your) appearances\b",
                r"\b(?:we're|we are) on the record\b",
                r"\bwe are off the record\b",
            )
        ):
            code = "R"
            code_for_spk[spk] = code
            used_codes.add(code)
            m = re.search(
                r"(?:court reporter,\s*|my name is\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})",
                joined,
                re.I,
            )
            speaker_names[code] = m.group(1) if m else "Court Reporter"
            continue

        if "VG" not in used_codes and any(
            re.search(pat, joined, re.I)
            for pat in (
                r"\bquick audio check\b",
                r"\bhave you count to 10\b",
                r"\bturn everything over to\b",
                r"\brecording just for transcript purposes\b",
                r"\bon the video record\b",
            )
        ):
            code = _pick_code(["VG"], used_codes)
            code_for_spk[spk] = code
            custom_labels[code] = "THE VIDEOGRAPHER:"
            speaker_names[code] = "Videographer"
            used_codes.add(code)
            continue

        if any(
            re.search(pat, joined, re.I)
            for pat in (
                r"\b(?:next matter is|calling cause)\b",
                r"\bwe are in recess\b",
                r"\bobjection is (?:sustained|overruled)\b",
                r"\bState of Texas versus\b",
            )
        ):
            code = "C"
            code_for_spk[spk] = code
            used_codes.add(code)
            speaker_names[code] = "Judge"
            continue

    # Pass 2: Identify Examining / Appearing Attorneys from introductions or "for plaintiff/defendant/State"
    for spk, entries in by_spk.items():
        if spk in code_for_spk:
            continue
        joined = " ".join(txt for _, txt in entries)
        att_name = None

        # Check explicit appearance line per-turn: "Rachel Okafor for the defendant" or "Michael Delaney for plaintiff"
        app_pat = re.compile(
            r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\s+(?i:for\s+(?:the\s+)?(?:Plaintiff|Defendant|State|Defense|Respondent|Petitioner))\b"
        )
        for _, turn_txt in entries:
            m_app = app_pat.search(turn_txt)
            if m_app:
                cand = m_app.group(1).strip()
                while True:
                    stripped = re.sub(
                        r"^(?:Then|And|So|Well|Yes|Okay|Ok|I|Am|Is|This|Hi|Hello|Ma'am|Sir)\s+",
                        "",
                        cand,
                        flags=re.I,
                    ).strip()
                    if stripped == cand:
                        break
                    cand = stripped
                if cand and cand.lower() not in {"yes i am", "i am", "for"}:
                    att_name = cand
                    break

        if not att_name:
            m_my = re.search(
                r"\b[Mm]y name is\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})[.,]?\s+(?:[Aa]nd\s+)?I\s+[Rr]epresent\b",
                joined,
            )
            if m_my:
                att_name = m_my.group(1).strip()

        if not att_name and re.search(r"\b(?:Yes,\s+)?I\s+am\s+for\s+(?:Plaintiff|Defendant|the\s+State)\b", joined, re.I):
            # Look at the immediately preceding turn for "Mr./Ms. LastName?"
            first_idx = entries[0][0]
            if first_idx > 0:
                prev_q = cleaned_turns[first_idx - 1]["text"]
                m_call = re.search(r"\b(?:Mr|Ms|Mrs)\.\s+([A-Z][a-z]{2,})\b", prev_q)
                if m_call:
                    att_name = f"{m_call.group(0)}"

        # Check question volume heuristic or "counsel" address + "my client" if name spotted earlier
        if att_name:
            # Handle "Mr. Delaney" + first-name mention
            if att_name.startswith(("Mr.", "Ms.", "Mrs.")):
                last = att_name.split()[-1]
                label_str = f"{att_name.split()[0].upper()} {last.upper()}:"
                display_name = att_name
            else:
                last = att_name.split()[-1]
                label_str = _infer_honorific(att_name, all_text)
                display_name = att_name

            first_letter = last[0].upper()
            code = _pick_code([first_letter, last[:2].upper(), "AT"], used_codes)
            code_for_spk[spk] = code
            custom_labels[code] = label_str
            speaker_names[code] = display_name
            used_codes.add(code)

    # Pass 3: Identify the Witness (sworn or states full legal name or primary respondent to questions)
    best_wit_spk = None
    best_wit_score = -1
    for spk, entries in by_spk.items():
        if spk in code_for_spk:
            continue
        joined = " ".join(txt for _, txt in entries)
        score = len(entries)
        if re.search(r"\bsolemnly swear\b", " ".join(cleaned_turns[max(0, i - 1)]["text"] for i, _ in entries), re.I):
            score += 500
        if re.search(r"\bmaiden name\b|\bsocial security\b|\bdriver's license\b|\breside\b", " ".join(cleaned_turns[max(0, i - 1)]["text"] for i, _ in entries), re.I):
            score += 400
        if len(entries) > 5 and score > best_wit_score:
            best_wit_score = score
            best_wit_spk = spk
    if best_wit_spk:
        code_for_spk[best_wit_spk] = "W"
        used_codes.add("W")
        # Try extracting full name from "full legal name" answer
        wit_name = "The Witness"
        for i, txt in by_spk[best_wit_spk]:
            if i > 0 and "full legal name" in cleaned_turns[i - 1]["text"].lower():
                m_wn = re.search(r"(?:It's|My name is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})", txt)
                if m_wn:
                    wit_name = m_wn.group(1)
                    break
        speaker_names["W"] = wit_name

    # Pass 4: Already-human-named speaker headers vs generic speakers (Speaker 1, SPEAKER_01, Speaker A)
    unnamed_counter = 1
    for spk in by_spk:
        if spk in code_for_spk:
            continue
        clean_spk = spk.strip().rstrip(":")
        if re.match(r"^(?:Speaker(?:[_\s]+[A-Za-z0-9]+|[0-9]+)|SPEAKER[_\s]*\d+|U)$", clean_spk, re.I):
            code = _pick_code([f"S{unnamed_counter}"], used_codes)
            code_for_spk[spk] = code
            custom_labels[code] = f"SPEAKER {unnamed_counter}:"
            speaker_names[code] = clean_spk.replace("_", " ").title()
            used_codes.add(code)
            unnamed_counter += 1
        else:
            letters = re.sub(r"[^A-Za-z0-9]", "", clean_spk.upper())[:3] or "SP"
            code = _pick_code([letters, letters[:2], letters[:1]], used_codes)
            code_for_spk[spk] = code
            custom_labels[code] = clean_spk.upper() + ":"
            speaker_names[code] = clean_spk.title()
            used_codes.add(code)

    pr = get_proceeding_rule(proceeding_type)
    if pr["id"] == "recorded_media":
        out = [
            "// Draft transcript segments",
            "P: (Beginning of recording)",
            "N:",
        ]
    elif pr["id"] in ("oral_deposition", "euo"):
        out = [
            "// Draft transcript segments",
            "N:                   " + ("ORAL DEPOSITION" if pr["id"] == "oral_deposition" else "EXAMINATION UNDER OATH"),
            "N:",
        ]
    else:
        out = [
            "// Draft transcript segments",
            "N:                   P-R-O-C-E-E-D-I-N-G-S:",
            "N:",
        ]
    dl = _date_line(hearing_date)
    if dl and pr["id"] != "recorded_media":
        out.append("N: " + " " * max(0, int(round(33.5 - len(dl) / 2.0))) + dl)
        out.append("N:")

    # Speakers are identified (above) on the recognizer's own turns, whose counts matter to that logic; only now,
    # when writing the transcript, are one speaker's consecutive pieces joined into one turn.
    cleaned_turns = merge_stacked_turns(cleaned_turns)
    active_examiner: str | None = None
    court = pr["id"] not in ("oral_deposition", "euo")
    anchors = counsel_context(expected_names, case_title, roster_labels, all_text)
    prev_code = None
    for idx, t in enumerate(cleaned_turns):
        spk = t["speaker"]
        txt = normalize_punctuation(t["text"])
        if spk in ("Q", "A"):
            if pr.get("allow_qa", True):
                code = spk
            else:
                code = "U" if spk == "Q" else "W"
        elif spk != "U":
            code = code_for_spk.get(spk, "U")
        else:
            # Per-turn classification for undiarized Whisper/ASR segments
            prev_txt = cleaned_turns[idx - 1]["text"] if idx > 0 else ""
            code = "U"
            if court:
                # Court hearings: label only high-confidence anchor turns (precision over recall: a wrong label would
                # teach the voice check the wrong voice).  Everything else stays U for a person or the voice check.
                code = _court_anchor(txt, prev_txt, prev_code, anchors, used_codes, custom_labels, speaker_names,
                                     all_text)
            elif any(
                re.search(p, txt, re.I)
                for p in (
                    r"\bcourt reporter\b",
                    r"\bTexas CSR\b",
                    r"\bsolemnly swear or affirm\b",
                    r"\badministered the oath\b",
                    r"\b(?:we're|we are) on the record\b",
                    r"\bwe are off the record\b",
                    r"\bstate (?:their|your) appearances\b",
                )
            ):
                code = "R"
                m = re.search(r"(?:court reporter,\s*|my name is\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})", txt, re.I)
                speaker_names["R"] = m.group(1) if m else speaker_names.get("R", "Court Reporter")
            elif any(
                re.search(p, txt, re.I)
                for p in (
                    r"\bquick audio check\b",
                    r"\bcount to 10\b",
                    r"\bturn everything over to\b",
                )
            ):
                code = _pick_code(["VG"], used_codes)
                used_codes.add(code)
                custom_labels[code] = "THE VIDEOGRAPHER:"
                speaker_names[code] = "Videographer"
            elif any(
                re.search(p, txt, re.I)
                for p in (
                    r"\b(?:next matter is|calling cause)\b",
                    r"\bwe are in recess\b",
                    r"\bobjection is (?:sustained|overruled)\b",
                )
            ):
                code = "C"
                speaker_names["C"] = speaker_names.get("C", "Judge")
            else:
                m_app = re.search(
                    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\s+(?i:for\s+(?:the\s+)?(?:Plaintiff|Defendant|State|Defense|Respondent|Petitioner))\b",
                    txt,
                )
                if m_app:
                    cand = re.sub(r"^(?:Then|And|So|Well|Yes|Okay|Ok|I|Am|Is|This|Hi|Hello)\s+", "", m_app.group(1).strip(), flags=re.I).strip()
                    if cand and len(cand.split()) >= 1:
                        code = _counsel_code(cand, None, anchors, used_codes, custom_labels, speaker_names, all_text)
                        active_examiner = code
                elif re.search(r"\b(?:my name is|full legal name)\b", prev_txt, re.I) or re.search(
                    r"\bsolemnly swear\b", prev_txt, re.I
                ):
                    code = "W"
                    speaker_names["W"] = speaker_names.get("W", "The Witness")
                elif active_examiner and txt.endswith("?") and len(txt.split()) >= 4:
                    code = active_examiner
        prev_code = code
        out.append(f"{code}: {_format_sent_double_space(txt)}")

    out.append("MARK: adjourn")
    return out, custom_labels, speaker_names, {"turns": len(cleaned_turns), "speakers_named": len(speaker_names),
                                               "spelling_candidates": spelling_candidates}


def extract_proper_nouns_from_text(text: str) -> list[str]:
    """Extract candidate person/entity names from a Notice, Subpoena, or Case Note."""
    stop = {
        "THE", "AND", "FOR", "STATE", "TEXAS", "COUNTY", "DISTRICT", "COURT",
        "CAUSE", "NO", "PLAINTIFF", "DEFENDANT", "NOTICE", "DEPOSITION",
        "SUBPOENA", "EXHIBIT", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY",
        "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER",
        "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
    }
    found: list[str] = []
    # Multi-word Proper Names like "Dee Ann Whitlock", "Rachel Okafor", "Michael Delaney"
    for m in re.finditer(r"\b((?:(?:Mr|Mrs|Ms|Dr)\.\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b", text):
        cand = m.group(1).strip()
        words = [w.strip(".,").upper() for w in cand.split()]
        if any(w in stop for w in words):
            continue
        if cand not in found:
            found.append(cand)
        if len(found) >= 25:
            break
    return found


def upgrade_job_transcript(
    job_path: str,
    who: str,
    raw_text: str | None = None,
    overwrite: bool = True,
    keep_roster: bool = False,
) -> dict:
    """Resolve speakers and spelled words on a job and write clean part01.txt + roster."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {})
    expected_names = list(rec.get("expected_names") or [])

    if raw_text is not None:
        turns = parse_raw_transcript(raw_text, pj.get("labels"))
    else:
        existing_parts = read_parts(files.parts_dir())
        if not existing_parts:
            raise ValueError("No transcript lines found to upgrade.")
        turns = []
        lab_map = dict(BUILTIN_LABELS)
        lab_map.update(pj.get("labels") or {})
        for p in existing_parts:
            if p["code"] in EXPLICIT_LINE_SKIP:
                continue
            spk = p["code"]
            if spk != "U" and spk in lab_map:
                spk = lab_map[spk].rstrip(":").strip()
            turns.append({"speaker": spk, "text": p["text"]})

    pt = rec.get("proceeding_type") or pj.get("proceeding_type") or DEFAULT_PROCEEDING_TYPE
    lines, custom_labels, speaker_names, meta = infer_speakers_and_labels(
        turns,
        hearing_date=rec.get("hearing_date"),
        expected_names=expected_names,
        proceeding_type=pt,
        roster_labels=pj.get("labels") or {},
        case_title=pj.get("case"),
    )

    parts_dir = files.parts_dir()
    os.makedirs(parts_dir, exist_ok=True)
    before = parts_hash(parts_dir)
    for old_part in glob.glob(os.path.join(parts_dir, "part*.txt")):
        os.remove(old_part)
    atomic_write_text(os.path.join(parts_dir, "part01.txt"), "\n".join(lines) + "\n")
    after = parts_hash(parts_dir)
    # spelling differences the draft noticed but did not apply (zero-guess rule): the review list offers them
    cands = (meta or {}).pop("spelling_candidates", None) or []
    write_json(files.spelling_candidates, {"parts_sha256": after, "candidates": cands})

    old_labels = dict(pj.get("labels") or {})
    old_names = dict((pj.get("speakers") or {}).get("names") or {})
    pj.setdefault("labels", {}).update(custom_labels)
    # Remove unused legacy keys no longer referenced if replacing cleanly
    if raw_text is not None or overwrite:
        pj["labels"] = custom_labels
    pj.setdefault("speakers", {})["names"] = speaker_names
    if keep_roster:
        # a redraft keeps the roster the reporter built for every speaker code still in the draft
        used = {ln.split(":", 1)[0] for ln in lines if ":" in ln}
        pj["labels"] = dict({k: v for k, v in old_labels.items() if k in used}, **custom_labels)
        pj["speakers"]["names"] = dict({k: v for k, v in old_names.items() if k in used}, **speaker_names)
    body = pj.get("body_minutes") or [0, 9999]
    if body[0] == 0 and body[1] >= 9999:
        from . import audio as audio_mod
        dur_s = audio_mod.duration_s(pj) or rec.get("duration_s")
        if dur_s and dur_s > 0:
            pj["body_minutes"] = [0.0, round(float(dur_s) / 60.0, 4)]
        elif raw_text is None:
            pj["body_minutes"] = [0.0, 9999]
    write_json(files.job_path, pj)

    # Record stage completion for draft (and mark ready_for_editing)
    rid = "%s:draft:%s" % (pj["job_id"], now_iso().replace(":", "").replace("-", ""))
    append_jsonl(
        files.stages,
        {
            "run_id": rid,
            "job_id": pj["job_id"],
            "stage": "draft",
            "status": "done",
            "started_at": now_iso(),
            "finished_at": now_iso(),
            "run_by": who,
            "exit": 0,
            "parts_sha256": after,
            "detail": "%d speaker-named turns" % (meta or {}).get("turns", 0),
        },
    )
    items_mod.refresh(job_path)
    audit.log(
        files,
        pj["job_id"],
        "smart_cleanup",
        reviewer=who,
        input_sha256=before,
        output_sha256=after,
        after={"labels": pj["labels"], "speaker_names": speaker_names, **(meta or {}),
               "spelling_candidates": len(cands)},
    )
    return {
        "turns": (meta or {}).get("turns", 0),
        "labels": pj["labels"],
        "speaker_names": speaker_names,
        "parts_sha256": after,
    }
