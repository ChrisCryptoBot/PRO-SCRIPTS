"""The watch folder (E-1): drop a recording in an inbox folder, a job appears, the automatic chain starts.

Rules it keeps (fail closed and loud):
  - OFF until a person turns it on and names a folder (Settings);
  - a file is touched only once it has stopped changing, so a half-copied file is never read;
  - the same recording never makes two jobs: it is recognised by its content (SHA-256), not its name or place;
  - a file that is not audio, or cannot be read as audio, is skipped with a plain sentence on screen and in the
    inbox log; it never becomes a job that fails later;
  - the inbox itself is never written to or deleted from.  The only exception is a setting the person turns on
    (`watch_move_processed`), which moves finished files into an `_processed` subfolder;
  - a recording split into numbered parts ("Part 1", "Part 2", "2 of 3") is held, never made into a job per part
    and never joined by guesswork: a person joins the parts in order into one file and drops that in (M-7);
  - every event is one plain sentence in `inbox_log.jsonl` (in the workspace data folder), and a job made here is
    marked in its own audit log.
Case details are read from the file and folder names where possible; whatever is not there is left blank.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import wave
from collections import deque

from . import audit, workspace
from .store import JobFiles, append_jsonl, now_iso, read_json, write_json

log = logging.getLogger("pro_scripts")

AUDIO_EXT = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".wma", ".aac", ".mp4")
TEMP_SUFFIX = (".part", ".tmp", ".crdownload", ".download", ".filepart", ".partial", ".swp")
SCAN_EVERY_S = 5.0
MAX_DEPTH = 2                       # the inbox, and case folders one level down
WHO = "VeriKat Inbox"
PROCESSED = "_processed"
HEARING_WORDS = ("hearing", "motion", "deposition", "trial", "arraignment", "bond", "sentencing", "plea", "docket",
                 "conference", "revocation", "pretrial", "pre-trial", "status")


# --------------------------------------------------------------------------- one hearing in several files (M-7)
_PART = re.compile(r"(?:^|[\s._-])(?:part|pt|disc|tape|side)[\s._-]*(\d{1,2})(?!\d)", re.I)
_OF = re.compile(r"(?:^|[\s._(-])(\d{1,2})[\s._-]*of[\s._-]*(\d{1,2})(?!\d)", re.I)


def part_of(name):
    """('stem without the part marker', part number, total or None) when a file name says it is one part of a
    recording, else None.  'Stone_hearing_part2.mp3' -> ('stone_hearing', 2, None)."""
    stem = os.path.splitext(os.path.basename(name))[0]
    m = _OF.search(stem)
    if m and int(m.group(2)) > 1:
        return (re.sub(r"[\s._-]+", " ", stem[:m.start()] + stem[m.end():]).strip().lower(), int(m.group(1)),
                int(m.group(2)))
    m = _PART.search(stem)
    if m:
        return re.sub(r"[\s._-]+", " ", stem[:m.start()] + stem[m.end():]).strip().lower(), int(m.group(1)), None
    return None


def held_part(path):
    """A plain sentence when `path` is part of a recording split into several files, else None.  A file named as a
    part is held even when it is alone ("Part 1" downloaded a minute before "Part 2" must not start as a whole
    hearing); a person joins the parts, or renames a file that really is the whole recording."""
    me = part_of(path)
    if not me:
        return None
    stem, n, total = me
    folder = os.path.dirname(path)
    others = []
    try:
        for e in os.scandir(folder):
            if e.path == path or not e.name.lower().endswith(AUDIO_EXT):
                continue
            o = part_of(e.name)
            if o and o[0] == stem and o[1] != n:
                others.append(e.name)
    except OSError:
        pass
    name = os.path.basename(path)
    with_ = (" (with %s)" % ", ".join(sorted(others)[:4])) if others else ""
    return ("%s looks like part %d%s of a hearing split into several files%s, so no job was made. Join the parts in "
            "order into one file and drop that in; if it is the whole recording, rename it without the part number."
            % (name, n, (" of %d" % total) if total else "", with_))


# --------------------------------------------------------------------------- reading the file name
def parse_hints(relpath):
    """Case details a person would read off the file name and folder: {title, hearing_date, hearing_type}.
    Anything not there is None.  e.g. '2026-11-17_State_v_Stone_Bond_Hearing.mp3'."""
    stem = os.path.splitext(os.path.basename(relpath))[0]
    folder = os.path.basename(os.path.dirname(relpath)) if os.path.dirname(relpath) else ""
    date = None
    m = re.search(r"(20\d{2})[-_.](\d{1,2})[-_.](\d{1,2})", stem) or re.search(r"(20\d{2})(\d{2})(\d{2})", stem)
    if m:
        y, mo, d = m.groups()
        date = (y, int(mo), int(d))
    else:
        m = re.search(r"(\d{1,2})[-_.](\d{1,2})[-_.](20\d{2})", stem)
        if m:
            mo, d, y = m.groups()
            date = (y, int(mo), int(d))
    iso = None
    if date and 1 <= date[1] <= 12 and 1 <= date[2] <= 31:
        iso = "%s-%02d-%02d" % (date[0], date[1], date[2])
    rest = re.sub(r"(20\d{2})[-_.]?\d{1,2}[-_.]?\d{1,2}|\d{1,2}[-_.]\d{1,2}[-_.]20\d{2}", " ", stem)
    rest = re.sub(r"[_\-]+", " ", rest)
    rest = re.sub(r"\bv\b\.?", "v.", rest, flags=re.I)
    rest = re.sub(r"\s+", " ", rest).strip()
    hearing = None
    words = rest.split()
    for i, w in enumerate(words):
        if w.lower() in HEARING_WORDS:
            j = i + 1                                   # "Bond Hearing", "Status Conference", "Motion to Suppress"
            while j < len(words):
                if words[j].lower() in HEARING_WORDS:
                    j += 1
                elif words[j].lower() in ("to", "of", "for") and j + 1 < len(words):
                    j += 2
                else:
                    break
            hearing = " ".join(words[i:j]).title()
            break
    title = rest or None
    if folder and (not title or not re.search(r"\bv\.", title)) and re.search(r"[A-Za-z]{3}", folder) \
            and folder.lower() not in (PROCESSED, "inbox"):
        title = ("%s - %s" % (folder.replace("_", " ").strip(), title)) if title else folder.replace("_", " ").strip()
    return {"title": title, "hearing_date": iso, "hearing_type": hearing}


# --------------------------------------------------------------------------- is it audio, and readable
_SIG = {
    ".wav": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WAVE",
    ".mp3": lambda h: h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0),
    ".m4a": lambda h: h[4:8] == b"ftyp",
    ".mp4": lambda h: h[4:8] == b"ftyp",
    ".flac": lambda h: h[:4] == b"fLaC",
    ".ogg": lambda h: h[:4] == b"OggS",
    ".wma": lambda h: h[:4] == b"\x30\x26\xb2\x75",
    ".aac": lambda h: len(h) > 1 and h[0] == 0xFF and (h[1] & 0xF0) == 0xF0 or h[:3] == b"ID3",
}


def readable_as_audio(path):
    """(True, "") or (False, why).  Checks the file's own header; a deeper decode problem is caught, in plain
    words, when the transcription step runs."""
    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False, "it could not be opened"
    if not head:
        return False, "it is empty"
    ok = _SIG.get(ext)
    if ok is None or not ok(head):
        return False, "its contents do not look like %s audio" % ext.lstrip(".").upper()
    if ext == ".wav":
        try:
            with wave.open(path, "rb") as w:
                if w.getnframes() <= 0 or w.getframerate() <= 0:
                    return False, "it holds no sound"
        except (wave.Error, EOFError):
            return False, "the WAV header is damaged"
    return True, ""


def sha256_of(path, chunk=8 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# --------------------------------------------------------------------------- the watcher
class Inbox:
    """Polls the watch folder.  `enqueue(job_path, who)` starts the first stage of the chain and returns a run id.
    A polling loop, not a file-system hook: it has no extra dependency and a partly copied file is handled by the
    same size-and-time stability check either way."""

    def __init__(self, settings, reg, enqueue, publish=lambda e: None, create_job=None, clock=time.time):
        self.s, self.reg, self.enqueue, self.publish, self.clock = settings, reg, enqueue, publish, clock
        self._create_job = create_job
        self._seen = {}                 # path -> [size, mtime, first_unchanged_ts]
        self._done = {}                 # path -> (size, mtime): already dealt with, do not look again
        self.events = deque(maxlen=100)
        self.last_scan_at = None
        self.scanning = False
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.waiting = 0
        self.error = None
        for e in (read_json(self._state_path(), {}) or {}).get("recent", []):
            self.events.append(e)

    # ------------------------------------------------------------ storage
    def _state_path(self):
        return os.path.join(self.s.data_root, "inbox_state.json")

    def _log_path(self):
        return os.path.join(self.s.data_root, "inbox_log.jsonl")

    def _known(self):
        return (read_json(self._state_path(), {}) or {}).get("hashes", {})

    def _remember(self, sha, job_id, name):
        st = read_json(self._state_path(), {}) or {}
        st.setdefault("hashes", {})[sha] = {"job_id": job_id, "file": name, "at": now_iso()}
        st["recent"] = list(self.events)
        write_json(self._state_path(), st)

    def _event(self, status, file, message, job_id=None):
        e = {"at": now_iso(), "status": status, "file": file, "message": message, "job_id": job_id}
        self.events.appendleft(e)
        try:
            os.makedirs(self.s.data_root, exist_ok=True)
            append_jsonl(self._log_path(), e)
            st = read_json(self._state_path(), {}) or {}
            st["recent"] = list(self.events)
            write_json(self._state_path(), st)
        except OSError:
            pass
        self.publish({"type": "inbox_event", **e})

    # ------------------------------------------------------------ one pass
    def config(self):
        w = workspace.get_workspace(self.s)
        return (str(w.get("watch_folder") or "").strip(), bool(w.get("watch_enabled")),
                bool(w.get("watch_move_processed", False)))

    def status(self):
        folder, enabled, mv = self.config()
        exists = bool(folder) and os.path.isdir(folder)
        return {"enabled": enabled, "folder": folder, "folder_exists": exists, "move_processed": mv,
                "watching": bool(enabled and exists), "scanning": self.scanning, "last_scan_at": self.last_scan_at,
                "waiting": self.waiting, "error": self.error, "recent": list(self.events)[:30]}

    def _walk(self, root):
        stack = [(root, 0)]
        while stack:
            d, depth = stack.pop()
            try:
                it = list(os.scandir(d))
            except OSError:
                continue
            for e in it:
                if e.name.startswith((".", "~", "$")):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH and e.name != PROCESSED:
                        stack.append((e.path, depth + 1))
                elif e.is_file(follow_symlinks=False):
                    yield e

    def scan_once(self):
        """One pass.  Returns the number of jobs made.  Never raises: a problem becomes a sentence."""
        folder, enabled, move = self.config()
        self.error = None
        if not enabled or not folder:
            self.waiting = 0
            return 0
        if not os.path.isdir(folder):
            msg = "The watch folder could not be found on this PC. Check the folder in Settings."
            if not self.events or self.events[0].get("message") != msg:
                self._event("failed", "", msg)
            self.error = msg
            return 0
        self.scanning = True
        made, waiting, now = 0, 0, self.clock()
        try:
            for e in self._walk(folder):
                try:
                    made += self._one(e, folder, now, move)
                except Exception as ex:                                  # one bad file must not stop the rest
                    log.exception("watch folder: %s", e.path)
                    try:
                        self._done[e.path] = self._sig(e)
                    except OSError:
                        pass
                    self._event("failed", e.name, "%s could not be turned into a job. Check that it opens normally, "
                                                   "then drop it in again." % e.name)
                if e.path in self._seen and e.path not in self._done:
                    waiting += 1
        finally:
            self.waiting = waiting
            self.scanning = False
            self.last_scan_at = now_iso()
        return made

    @staticmethod
    def _sig(e):
        st = e.stat()
        return (st.st_size, int(st.st_mtime))

    def _one(self, e, root, now, move):
        path, name = e.path, e.name
        sig = self._sig(e)
        if self._done.get(path) == sig:
            return 0
        low = name.lower()
        if low.endswith(TEMP_SUFFIX):
            return 0                                                     # a copy in progress: not ours yet
        if not low.endswith(AUDIO_EXT):
            self._done[path] = sig
            self._event("ignored", name, "%s was ignored: only audio files (WAV, MP3, M4A, FLAC, OGG, WMA, AAC, "
                                         "MP4) are read." % name)
            return 0
        # stability: size and time unchanged for the whole waiting period, and the file opens for reading
        prev = self._seen.get(path)
        if prev is None or (prev[0], prev[1]) != sig:
            self._seen[path] = [sig[0], sig[1], now]
            return 0
        if now - prev[2] < self._stable_s():
            return 0
        try:
            with open(path, "rb") as f:
                f.read(1)
        except OSError:
            return 0                                                     # still locked by whatever is copying it
        if sig[0] <= 0:
            return 0
        held = held_part(path)
        if held:
            self._done[path] = sig
            self._event("held", name, held)
            return 0
        ok, why = readable_as_audio(path)
        if not ok:
            self._done[path] = sig
            self._event("failed", name, "%s could not be read as audio (%s), so no job was made. Check that the file "
                                        "plays on this PC, or export it again as WAV or MP3." % (name, why))
            return 0
        sha = sha256_of(path)
        known = self._known().get(sha)
        if known:
            self._done[path] = sig
            self._event("duplicate", name, "%s was already imported as job %s, so nothing new was made."
                        % (name, known["job_id"]), known["job_id"])
            return 0
        jp = self._make_job(path, os.path.relpath(path, root))
        job_id = JobFiles(jp).pipeline_job()["job_id"]
        self._remember(sha, job_id, name)
        self._done[path] = sig
        audit.log(JobFiles(jp), job_id, "comment", reviewer=WHO, note="Created from the watch folder",
                  after={"source_file": name, "sha256": sha})
        try:
            self.enqueue(jp, WHO)
            self._event("imported", name, "Created job %s from %s and started transcription." % (job_id, name), job_id)
        except Exception as ex:
            log.exception("watch folder: could not start transcription for %s", job_id)
            self._event("failed", name, "Job %s was created from %s, but transcription could not be started: %s"
                        % (job_id, name, ex if isinstance(ex, (ValueError, RuntimeError)) and len(str(ex)) < 160
                           else "start it from the job's Processing screen."), job_id)
        if move:
            try:
                dest_dir = os.path.join(root, PROCESSED)
                os.makedirs(dest_dir, exist_ok=True)
                shutil.move(path, os.path.join(dest_dir, name))
            except OSError:
                self._event("failed", name, "%s was imported, but it could not be moved to the %s folder." % (name, PROCESSED), job_id)
        return 1

    def _stable_s(self):
        v = getattr(self.s, "watch_stable_s", None)
        return 3.0 if v is None else float(v)

    def _make_job(self, path, rel):
        from . import jobs
        h = parse_hints(rel)
        title = h["title"] or os.path.splitext(os.path.basename(path))[0]
        fields = {"title": title, "audio_path": path, "hearing_date": h["hearing_date"] or "",
                  "hearing_type": h["hearing_type"] or "", "client": "", "auto_pipeline": True,
                  "format_profile": "none"}
        create = self._create_job or jobs.create_job
        return create(self.s, self.reg, fields, WHO)

    # ------------------------------------------------------------ the background loop
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="inbox-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(SCAN_EVERY_S):
            try:
                with self._lock:
                    self.scan_once()
            except Exception:                                            # never let the watcher die
                log.exception("watch folder scan failed")
