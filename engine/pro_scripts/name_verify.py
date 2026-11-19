"""Automatic name verification at the audio (E-7).

For every place a known name (or one of its spoken variants) appears in the draft, the recording is re-listened to
around that spot with the pipeline's own multi-decode (two models x two gain settings = four independent decodes).
Then, for each occurrence:

  VERIFIED  the audio supports the spelling the draft used (at least MIN_AGREE of the four decodes contain it).
            Nothing changes and no item is raised; it is only counted.
  PROPOSE   the draft's spelling is not supported but the expected spelling is (at least MIN_AGREE decodes agree on
            it).  A `name` review item carries the change, the four decodes and the clip.  A PERSON accepts it.
  DOUBT     neither spelling is supported AND at least MIN_AGREE decodes agree on one specific different spelling
            (e.g. "Reese" where the draft says "Reyes").  A `name` item with the four decodes, what they heard and
            the clip, but NO proposal: the person listens and decides.
  UNCONFIRMED  neither spelling is supported and the decodes do not agree on anything else either (noise, a name
            the models cannot spell without context).  That is weak evidence, so NO item is raised (it would bury
            the real ones; section 7A asks for flag precision); it is only counted and shown in the summary.

The machine never writes a name into the transcript.  Accepting an item is the only way a name changes, and the
decision goes through the same audit-logged path as every other item.  A text-only glossary item that the glossary
scan already raised is enriched with the same audio evidence, and loses its proposal if the audio does not agree on
the expected spelling.

The work is split so the slow part runs where the speech models live: `prepare` (engine) finds the occurrences and
the clips, `name_verify_worker.py` (the pipeline's Python) decodes them, `finish` (engine) decides and raises items.
"""
import os
import re

from . import audit, items as items_mod, names_prompt
from .parts import parts_hash, read_parts
from .store import JobFiles, now_iso, read_json, write_json

RANGES = "names_ranges.json"
OUT = "names_out.json"
SUMMARY = "names_verify.json"
MIN_AGREE = 2                    # PROCESS.md standard 3: a spelling counts only when at least two decodes agree
PAD_S = 1.0
WORD_PAD_S = 2.5                 # E-4: a mention found in the first pass's word times is re-listened at +-2.5 s
MAX_WINDOW_S = 7.0               # otherwise a line longer than this is cut to a window around the name's position
MAX_MERGED_S = 20.0              # neighbouring windows merge up to this length (one quiet mention never drags in a minute)
# A clip that is not settled at normal gain on the tight window is re-listened exactly as before E-4 (all four decodes
# over the earlier, wider window), so every doubt and proposal rests on the same evidence as it always did.
WIDE_WINDOW_S = 16.0
WIDE_MERGED_S = 60.0
MAX_CLIPS = 400
SKIP_CODES = {"X", "B", "N", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}
_TITLE = r"(?:Mr|Mrs|Ms|Miss|Dr|Judge|Hon)"


def tokens(text):
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'"))


def contains(haystack, needle):
    """True when the token list `needle` appears, in order and unbroken, inside `haystack`."""
    n = len(needle)
    return n > 0 and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


# --------------------------------------------------------------------------- deciding (pure)
def heard_instead(found, preferred, token_lists, min_ratio=0.6):
    """The most common spelling the decodes give in place of the name: (words, how many decodes) or (None, 0).
    A candidate is a run of words as long as the name that looks like it (or like the expected spelling) without
    being either."""
    import difflib
    from collections import Counter
    tf, tp = tokens(found), tokens(preferred)
    n = len(tf) or len(tp)
    targets = [" ".join(tf), " ".join(tp)]
    counts = Counter()
    for d in token_lists:
        cands = set()
        for i in range(len(d) - n + 1):
            span = d[i:i + n]
            if span == tf or span == tp:
                continue
            s = " ".join(span)
            if max(difflib.SequenceMatcher(None, s, t).ratio() for t in targets) >= min_ratio:
                cands.add(s)
        counts.update(cands)
    if not counts:
        return None, 0
    word, c = counts.most_common(1)[0]
    return word, c


def judge(found, preferred, decode_texts, min_agree=MIN_AGREE):
    """What the four decodes say about one occurrence.
    Returns {outcome, n_found, n_preferred, of, heard, n_heard}; outcome is verified / propose / doubt / unconfirmed."""
    toks = [tokens(t) for t in decode_texts]
    tf, tp = tokens(found), tokens(preferred)
    n_f = sum(1 for d in toks if contains(d, tf))
    n_p = sum(1 for d in toks if contains(d, tp))
    heard, n_h = heard_instead(found, preferred, toks)
    if n_f >= min_agree:
        outcome = "verified"                       # the audio supports what the draft says
    elif n_p >= min_agree and tf != tp:
        outcome = "propose"                        # the audio agrees on the expected spelling, not the draft's
    elif n_h >= min_agree:
        outcome = "doubt"                          # the audio agrees on something else: a person must listen
    else:
        outcome = "unconfirmed"                    # weak evidence either way: counted, not flagged
    return {"outcome": outcome, "n_found": n_f, "n_preferred": n_p, "of": len(toks), "heard": heard, "n_heard": n_h}


# --------------------------------------------------------------------------- finding the occurrences
def _forms(entry):
    forms = [(entry["name"], "preferred")] + [(v, "variant") for v in entry.get("variants", [])]
    parts = entry["name"].split()
    if len(parts) >= 2 and len(parts[-1]) >= 3:
        forms.append((parts[-1], "surname"))
    return forms


def word_window(words, start, end, found, preferred, pad=WORD_PAD_S, slack=2.0):
    """(t0, t1) around the first-pass words for this mention inside the line's time span, or None.  The name is looked
    for as written in the draft, as expected, and, failing both, as the closest-sounding word (the first pass may have
    misspelled it, which is why it is being checked)."""
    import difflib
    inside = [w for w in words if start - slack <= w[0] <= end + slack]
    if not inside:
        return None
    toks = [tokens(w[2]) for w in inside]
    flat = [(" ".join(t), w) for t, w in zip(toks, inside)]
    for target in (tokens(found), tokens(preferred)):
        n = len(target)
        for i in range(len(flat) - n + 1):
            if [f[0] for f in flat[i:i + n]] == target:
                return flat[i][1][0] - pad, flat[i + n - 1][1][1] + pad
    key = (tokens(found) or tokens(preferred) or [""])[-1]
    best = max(flat, key=lambda f: difflib.SequenceMatcher(None, f[0], key).ratio(), default=None)
    if best and difflib.SequenceMatcher(None, best[0], key).ratio() >= 0.75:
        return best[1][0] - pad, best[1][1] + pad
    return None


def find_occurrences(parts, entries, alignment, body_min, words=None):
    """-> (occurrences, skipped).  An occurrence is a name (or variant, or titled surname) in a spoken line that is
    tied to the audio and inside the confirmed record.  `skipped` counts those that could not be placed.
    `words`: first-pass [(start, end, word)]; when the mention is found there its window is tight (E-4)."""
    occ, skipped = [], 0
    lo = (body_min[0] or 0) * 60 - 5
    hi = (body_min[1] * 60 + 5) if body_min[1] and body_min[1] < 9999 else None
    for part in parts:
        if part["code"] in SKIP_CODES:
            continue
        text = part["text"]
        for e in entries:
            taken = []
            for form, kind in sorted(_forms(e), key=lambda f: -len(f[0])):
                if kind == "surname":
                    pat = re.compile(r"\b" + _TITLE + r"\.?\s+(" + re.escape(form) + r")\b", re.I)
                else:
                    pat = re.compile(r"\b(" + re.escape(form) + r")\b", re.I)
                for m in pat.finditer(text):
                    span = (m.start(1), m.end(1))
                    if any(s <= span[0] < t or s < span[1] <= t for s, t in taken):
                        continue                                       # already covered by a longer form
                    taken.append(span)
                    u = alignment.get(part["id"])
                    if not u or u.get("start") is None or u.get("end") is None:
                        skipped += 1
                        continue
                    if u["start"] < lo or (hi is not None and u["end"] > hi):
                        continue                                       # outside the record: not in the transcript
                    start, end = float(u["start"]), float(u["end"])
                    win = word_window(words or [], start, end, m.group(1), e["name"])
                    if win:
                        (t0, t1), how = win, "words"
                    elif end - start <= MAX_WINDOW_S:
                        t0, t1, how = start - PAD_S, end + PAD_S, "line"
                    else:
                        frac = span[0] / max(1, len(text))
                        mid = start + frac * (end - start)
                        t0, t1, how = mid - MAX_WINDOW_S / 2, mid + MAX_WINDOW_S / 2, "estimate"
                    if end - start <= WIDE_WINDOW_S:                    # the pre-E-4 window, kept for the full pass
                        w0, w1 = start - PAD_S, end + PAD_S
                    else:
                        wmid = start + span[0] / max(1, len(text)) * (end - start)
                        w0, w1 = wmid - WIDE_WINDOW_S / 2, wmid + WIDE_WINDOW_S / 2
                    occ.append({"line_id": part["id"], "line_raw": part["raw"], "text": text, "entry_id": e["id"],
                                "preferred": e["name"], "found": m.group(1), "kind": kind, "span": list(span),
                                "t0": max(0.0, round(t0, 2)), "t1": round(t1, 2), "window": how,
                                "wide": [max(0.0, round(w0, 2)), round(w1, 2)]})
    return occ, skipped


def build_clips(occ):
    """Merge overlapping windows (up to MAX_MERGED_S) and tell each occurrence which clip holds it."""
    order = sorted(range(len(occ)), key=lambda i: (occ[i]["t0"], occ[i]["t1"]))
    clips = []
    for i in order:
        o = occ[i]
        wide = o.get("wide") or [o["t0"], o["t1"]]
        if clips and o["t0"] <= clips[-1]["t1"] and max(o["t1"], clips[-1]["t1"]) - clips[-1]["t0"] <= MAX_MERGED_S:
            c = clips[-1]
            c["t1"] = max(c["t1"], o["t1"])
            c["wide_t0"], c["wide_t1"] = min(c["wide_t0"], wide[0]), max(c["wide_t1"], wide[1])
        else:
            clips.append({"t0": o["t0"], "t1": o["t1"], "wide_t0": wide[0], "wide_t1": wide[1]})
        o["clip"] = len(clips) - 1
    for c in clips:                                    # the full pass never runs on more than the old maximum
        c["wide_t1"] = round(min(c["wide_t1"], c["wide_t0"] + WIDE_MERGED_S), 2)
    return clips


# --------------------------------------------------------------------------- the engine steps
def _paths(files):
    return files.p(RANGES), files.p(OUT), files.p(SUMMARY)


def prepare(job_path, settings):
    """Before the audio pass: run the text check, find occurrences, write the clip list.
    Returns {"skip": True, "note": ...} when there is nothing to listen to."""
    from . import jobs, workspace
    files = JobFiles(job_path)
    state = names_prompt.load(files)
    entries = [e for e in state["entries"] if not e.get("removed")]
    workspace.scan_glossary_consistency(job_path, settings, jobs.Registry(settings))      # stamps the text-only name check
    rng_p, out_p, sum_p = _paths(files)
    for p in (out_p,):
        if os.path.exists(p):
            os.remove(p)                                                  # never read an old pass as this one
    if not entries:
        write_json(sum_p, {"at": now_iso(), "occurrences": 0, "note": "no expected names"})
        _stamp(files, 0, 0, 0, 0, 0, 0, "no expected names")
        return {"skip": True, "note": "There are no expected names, so there is nothing to check at the audio."}
    pj = files.pipeline_job()
    alignment = {u["id"]: u for u in (read_json(os.path.join(files.work_dir(), "alignment.json"), []) or [])}
    from .undrafted import _first_pass_words
    occ, skipped = find_occurrences(read_parts(files.parts_dir()), entries, alignment, pj.get("body_minutes") or [0, 9999],
                                    words=_first_pass_words(pj))
    capped = False
    if len(occ) > MAX_CLIPS:
        occ, capped = sorted(occ, key=lambda o: o["t0"])[:MAX_CLIPS], True
    clips = build_clips(occ)
    # min_agree travels with the clips so the worker's early exit uses the same rule as `judge` (E-4)
    write_json(rng_p, {"clips": clips, "occurrences": occ, "skipped_without_audio_position": skipped, "capped": capped,
                       "min_agree": MIN_AGREE})
    if not occ:
        write_json(sum_p, {"at": now_iso(), "occurrences": 0, "note": "no occurrences"})
        _stamp(files, 0, 0, 0, 0, 0, skipped, "no occurrences")
        return {"skip": True, "note": "None of the expected names appear in the transcript yet, so there is nothing to check."}
    return {"skip": False, "clips": len(clips), "occurrences": len(occ)}


def _stamp(files, occurrences, verified, proposed, doubted, enriched, skipped, note=""):
    data = items_mod.load(files)
    data["name_verify"] = {"at": now_iso(), "parts_sha256": parts_hash(files.parts_dir()), "occurrences": occurrences,
                           "verified": verified, "proposed": proposed, "doubted": doubted, "unconfirmed": 0,
                           "enriched": enriched, "skipped": skipped, "note": note}
    items_mod.save(files, data)


def _decode_rows(clip):
    return [{"model": d.get("model"), "gain": d.get("gain"), "text": (d.get("text") or "").strip()}
            for d in clip.get("decodes", [])]


def finish(job_path):
    """After the audio pass: decide each occurrence, raise items, enrich the text-only ones, write the summary."""
    files = JobFiles(job_path)
    rng_p, out_p, sum_p = _paths(files)
    rng, out = read_json(rng_p, None), read_json(out_p, None)
    if not rng or not out or "clips" not in out:
        raise RuntimeError("The name check finished without any results. Run it again.")
    decodes = {c["i"]: _decode_rows(c) for c in out["clips"]}
    if len(decodes) < len(rng["clips"]):
        raise RuntimeError("The name check listened to only %d of %d clips. Run it again." % (len(decodes), len(rng["clips"])))
    data = items_mod.load(files)
    by_key = {it["key"]: it for it in data["items"]}
    seen, tally = set(), {"verified": 0, "propose": 0, "doubt": 0, "unconfirmed": 0}
    enriched = 0
    for o in rng["occurrences"]:
        rows = decodes[o["clip"]]
        texts = [r["text"] for r in rows]
        j = judge(o["found"], o["preferred"], texts)
        tally[j["outcome"]] += 1
        same_form = o["found"] == o["preferred"]
        key = "name|%s|%s|%s" % (o["line_id"], o["preferred"], o["found"])
        ev = {"decodes": rows, "agreement": {"agree": j["n_preferred"], "of": j["of"], "fill": o["preferred"]},
              "found": o["found"], "preferred": o["preferred"], "heard_as_written": j["n_found"],
              "heard_instead": j["heard"], "heard_instead_count": j["n_heard"],
              "source": "audio", "occurrence_kind": o["kind"]}
        clip = [rng["clips"][o["clip"]]["t0"], rng["clips"][o["clip"]]["t1"]]
        existing = by_key.get(key)
        if j["outcome"] in ("verified", "unconfirmed") and not existing:
            continue                                                 # nothing for a person to decide here
        if existing is not None:                                     # a text-only glossary item: add what the audio says
            if existing["status"] != "pending":
                seen.add(key)
                continue
            existing["clip"] = clip
            existing["evidence"] = dict(existing.get("evidence") or {}, **ev)
            if j["n_preferred"] < MIN_AGREE:
                existing["proposal"] = None                          # the audio does not agree on the expected spelling
                existing["summary"] = "%s -> %s: the audio does not clearly confirm it (%d of %d)" % (
                    o["found"], o["preferred"], j["n_preferred"], j["of"])
            else:
                existing["summary"] = "%s -> %s: heard as %s in %d of %d listens" % (
                    o["found"], o["preferred"], o["preferred"], j["n_preferred"], j["of"])
            seen.add(key)
            enriched += 1
            continue
        if same_form and j["outcome"] == "propose":
            continue
        n = data["counters"].get("name", 0) + 1
        data["counters"]["name"] = n
        if j["outcome"] == "propose":
            proposal = {"op": "edit", "preferred": o["preferred"], "text": _replace_at(o["text"], o["span"], o["preferred"])}
            summary = "%s -> %s: heard as %s in %d of %d listens" % (o["found"], o["preferred"], o["preferred"],
                                                                      j["n_preferred"], j["of"])
        else:
            proposal = None
            summary = "Draft says %s, but %d of %d listens heard \"%s\"" % (o["found"], j["n_heard"], j["of"], j["heard"])
        data["items"].append({
            "id": "NAM-%03d" % n, "kind": "name", "key": key, "status": "pending", "created_at": now_iso(),
            "decided_by": None, "decided_at": None, "decision": None, "line_id": o["line_id"],
            "line_raw": o["line_raw"], "summary": summary, "evidence": ev, "proposal": proposal, "clip": clip,
            "origin": "name_verify",
        })
        seen.add(key)
    # an audio item raised by an earlier pass that this pass no longer needs (now verified) goes away
    data["items"] = [it for it in data["items"]
                     if not (it.get("origin") == "name_verify" and it["status"] == "pending" and it["key"] not in seen)]
    data["name_verify"] = {"at": now_iso(), "parts_sha256": parts_hash(files.parts_dir()),
                           "occurrences": len(rng["occurrences"]), "verified": tally["verified"],
                           "proposed": tally["propose"], "doubted": tally["doubt"], "unconfirmed": tally["unconfirmed"],
                           "enriched": enriched,
                           "skipped": rng.get("skipped_without_audio_position", 0), "capped": bool(rng.get("capped")),
                           # E-4: how the work was saved (clips settled at normal gain; how each window was placed)
                           "clips": len(rng["clips"]), "clip_seconds": round(sum(c["t1"] - c["t0"] for c in rng["clips"]), 1),
                           "quiet_pass_skipped": out.get("quiet_pass_skipped", 0),
                           "windows": {k: sum(1 for o in rng["occurrences"] if o.get("window") == k)
                                       for k in ("words", "line", "estimate")},
                           "note": ""}
    items_mod.save(files, data)
    write_json(sum_p, data["name_verify"])
    return data["name_verify"]


def _replace_at(text, span, new):
    """The line's text with the name at `span` replaced (this is what an accepted name item writes)."""
    return text[:span[0]] + new + text[span[1]:]
