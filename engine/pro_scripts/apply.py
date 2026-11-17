"""Apply one human decision to the part files (G-24), with the audit trail (G-14).

Guardrails enforced here (SCOPING_ASSISTANT_SPEC §2):
  G1  nothing changes without a decision that names who made it; there is no auto-apply path.
  G2  protected disfluencies (uh-huh, uh-uh, mm-hmm, ...) are never changed by a machine
      proposal; a person can change one only with confirm_protected=True (audited).
  G4  every change is logged: who, when, before, after, evidence, input hash, tool version.
  G7  deterministic: the same part files + the same decisions give the same bytes.
Safety: the decision carries the line text the reviewer saw ("expect").  If the file no longer
says that (someone else edited it), nothing is written and Conflict explains why.

Decision fields:
  op            edit | fill | relabel | split | merge | insert | delete | keep | reject
  line_id       "part01.txt:12"     expect   the raw line as seen, e.g. "U: Absolutely."
  text          edit/insert: the new turn text
  code          relabel/insert: speaker code ("C", "M", "Q", ...); split: code of the new second line
  fill          fill: words for the (inaudible);  occurrence: which (inaudible) in the line (0 = first)
  at            split: character position in the turn text
  next_id, next_expect   merge: the following line to fold into this one
  decided_by    the person.  source: "human" | "machine" (accepting a machine proposal verbatim)
  item_id, evidence, confirm_protected
"""
import os
import re
import shutil

from . import audit
from .parts import LINE_RE, parse, parts_hash, protected_tokens, split_id
from .store import JobFiles, atomic_write_text, now_iso

FILE_OPS = {"edit", "fill", "relabel", "split", "merge", "insert", "delete"}
ALL_OPS = FILE_OPS | {"keep", "reject"}
INAUDIBLE = re.compile(r"\(inaudible[^)]*\)", re.I)
AUDIT_ACTION = {"edit": "edited", "fill": "accepted", "relabel": "relabeled", "split": "split",
                "merge": "merged", "insert": "inserted", "delete": "deleted", "keep": "kept",
                "reject": "rejected"}


class Conflict(Exception):
    def __init__(self, message, **detail):
        super().__init__(message)
        self.detail = detail


def _valid_codes(job_path):
    from .config import import_builder, load_settings
    bv = import_builder(load_settings())
    return set(bv.load_job(job_path)["_labels"]) | {"Q", "A", "P", "+", "N"}


def _read(path):
    text = open(path, encoding="utf-8-sig").read()
    return text.split("\n")


def _cr(raw):
    return "\r" if raw.endswith("\r") else ""


def _line(code, text, like):
    return "%s: %s%s" % (code, text, _cr(like))


def _fill_text(marker, fill, after):
    """Words that replace an (inaudible) mark keep the sentence punctuation the mark stood for.
    "(Inaudible.)" carries its period inside the parentheses, and a mark that ends the line ends the
    sentence: decodes come back without end punctuation, so add the period.  Never doubles one up."""
    fill = (fill or "").strip()
    tail = after.lstrip()
    closes_sentence = ("." in marker) or not tail
    if fill and closes_sentence and fill[-1] not in ".?!\"'" and tail[:1] not in (".", "?", "!", ",", ";", ":"):
        fill += "."
    return fill


def apply_decision(job_path, d):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    job_id = pj["job_id"]
    op = d.get("op")
    who = (d.get("decided_by") or "").strip()
    if op not in ALL_OPS:
        raise Conflict("unknown operation %r" % op)
    if not who:
        raise Conflict("a decision must name the person who made it (decided_by)")
    parts_dir = files.parts_dir()
    before_hash = parts_hash(parts_dir)

    if op in ("keep", "reject"):
        entry = audit.log(files, job_id, AUDIT_ACTION[op], reviewer=who, item_id=d.get("item_id"),
                          line_id=d.get("line_id"), before=d.get("expect"), after=d.get("expect"),
                          evidence=d.get("evidence"), input_sha256=before_hash, note=d.get("note"))
        return {"changed": False, "remap": {}, "audit": entry, "parts_sha256": before_hash}

    fn, ln = split_id(d["line_id"])
    path = os.path.join(parts_dir, fn)
    if not os.path.exists(path):
        raise Conflict("part file %s does not exist" % fn)
    L = _read(path)
    if not (1 <= ln <= len(L)):
        raise Conflict("%s has no line %d" % (fn, ln))
    cur = L[ln - 1]
    if cur.rstrip("\r") != (d.get("expect") or "").rstrip("\r"):
        raise Conflict("the line changed since you looked at it; reload and decide again",
                       line_id=d["line_id"], expected=d.get("expect"), found=cur.rstrip("\r"))
    p = parse(cur)
    if p is None:
        raise Conflict("%s is not a transcript line" % d["line_id"])
    code, text = p
    remap = {}
    new_L = list(L)
    before_txt, after_txt = cur.rstrip("\r"), None

    if op == "edit":
        new_L[ln - 1] = _line(code, d["text"], cur)
    elif op == "fill":
        hits = list(INAUDIBLE.finditer(text))
        k = int(d.get("occurrence", 0))
        if k >= len(hits):
            raise Conflict("that line has no (inaudible) number %d" % (k + 1))
        h = hits[k]
        new_L[ln - 1] = _line(code, text[:h.start()] + _fill_text(h.group(0), d["fill"], text[h.end():]) + text[h.end():], cur)
    elif op == "relabel":
        if d["code"] not in _valid_codes(job_path):
            raise Conflict("unknown speaker code %r (add it to the job's labels first)" % d["code"])
        new_L[ln - 1] = _line(d["code"], text, cur)
    elif op == "split":
        at = int(d["at"])
        a, b = text[:at].rstrip(), text[at:].lstrip()
        if not a or not b:
            raise Conflict("a split must leave words on both sides")
        new_L[ln - 1] = _line(code, a, cur)
        new_L.insert(ln, _line(d.get("code") or code, b, cur))
        remap = {"%s:%d" % (fn, i): "%s:%d" % (fn, i + 1) for i in range(ln + 1, len(L) + 1)}
        after_txt = new_L[ln - 1].rstrip("\r") + "\n" + new_L[ln].rstrip("\r")
    elif op == "merge":
        nfn, nln = split_id(d["next_id"])
        if nfn != fn or nln <= ln:
            raise Conflict("merge needs the next line in the same part file")
        between = [x for x in L[ln:nln - 1] if parse(x) is not None]
        if between:
            raise Conflict("there are other transcript lines between those two")
        nxt = L[nln - 1]
        if nxt.rstrip("\r") != (d.get("next_expect") or "").rstrip("\r"):
            raise Conflict("the second line changed since you looked at it", line_id=d["next_id"],
                           found=nxt.rstrip("\r"))
        q = parse(nxt)
        if q is None or q[0] != code:
            raise Conflict("only turns by the same speaker can be merged")
        new_L[ln - 1] = _line(code, text.rstrip() + " " + q[1].lstrip(), cur)
        del new_L[nln - 1]
        remap = {"%s:%d" % (fn, i): "%s:%d" % (fn, i - 1) for i in range(nln + 1, len(L) + 1)}
        remap[d["next_id"]] = "%s:%d" % (fn, ln)
        before_txt = before_txt + "\n" + nxt.rstrip("\r")
    elif op == "insert":
        if d["code"] not in _valid_codes(job_path):
            raise Conflict("unknown speaker code %r" % d["code"])
        if not LINE_RE.match("%s: x" % d["code"]):
            raise Conflict("bad code")
        new_L.insert(ln, _line(d["code"], d["text"], cur))
        remap = {"%s:%d" % (fn, i): "%s:%d" % (fn, i + 1) for i in range(ln + 1, len(L) + 1)}
        before_txt = None
        after_txt = new_L[ln].rstrip("\r")
    elif op == "delete":
        del new_L[ln - 1]
        remap = {"%s:%d" % (fn, i): "%s:%d" % (fn, i - 1) for i in range(ln + 1, len(L) + 1)}
        remap[d["line_id"]] = None
        after_txt = None

    if after_txt is None and op not in ("insert", "delete"):
        after_txt = new_L[ln - 1].rstrip("\r")
    if op == "insert":
        before_prot, after_prot = [], protected_tokens(after_txt)
    else:
        before_prot = protected_tokens(before_txt or "")
        after_prot = protected_tokens(after_txt or "")
    if op != "insert" and before_prot != after_prot:
        if d.get("source") == "machine":
            audit.log(files, job_id, "dropped_by_guardrail", reviewer=who, item_id=d.get("item_id"),
                      line_id=d["line_id"], before=before_txt, after=after_txt, input_sha256=before_hash,
                      rule="G2 protected disfluency")
            raise Conflict("a machine proposal may not change uh-huh / uh-uh / mm-hmm; edit it by hand if needed",
                           guardrail="G2")
        if not d.get("confirm_protected"):
            raise Conflict("this changes a protected word (%s); confirm to proceed"
                           % ", ".join(sorted(set(before_prot) ^ set(after_prot))), guardrail="G2",
                           needs_confirm=True)

    # snapshot, then write atomically
    os.makedirs(files.snapshots, exist_ok=True)
    stamp = now_iso().replace(":", "").replace("-", "")
    snap = os.path.join(files.snapshots, "%s_%s" % (stamp, fn))
    n = 1
    while os.path.exists(snap):
        n += 1
        snap = os.path.join(files.snapshots, "%s_%d_%s" % (stamp, n, fn))
    shutil.copy2(path, snap)
    atomic_write_text(path, "\n".join(new_L))
    after_hash = parts_hash(parts_dir)
    action = AUDIT_ACTION[op]
    if op == "fill" and d.get("source") != "machine":
        action = "edited"
    entry = audit.log(files, job_id, action, reviewer=who, item_id=d.get("item_id"), line_id=d["line_id"],
                      before=before_txt, after=after_txt, evidence=d.get("evidence"),
                      input_sha256=before_hash, output_sha256=after_hash, op=op,
                      source=d.get("source", "human"), snapshot=os.path.basename(snap),
                      remap=remap or None, confirm_protected=bool(d.get("confirm_protected")))
    return {"changed": True, "remap": remap, "audit": entry, "parts_sha256": after_hash}


def remap_id(line_id, remap):
    """Follow an old id through a remap (None = the line was removed)."""
    return remap.get(line_id, line_id) if line_id else line_id
