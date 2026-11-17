"""E-1: the watch folder, with fictional recordings made on the spot (one second of silence).  A fake clock and a
fake "start transcription" stand in for time and the pipeline; nothing here touches a real recording."""
import dataclasses
import hashlib
import json
import os
import wave

import pytest

from pro_scripts import audit, inbox, jobs, workspace
from pro_scripts.config import load_settings
from pro_scripts.store import JobFiles, read_json


def make_wav(path, seconds=1, fill=b"\x00\x00"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(fill * 8000 * seconds)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def rig(tmp_path):
    s = dataclasses.replace(load_settings(), jobs_root=str(tmp_path / "jobs"), data_root=str(tmp_path / "ws"),
                            delivery_dir=str(tmp_path / "out"), index_db=str(tmp_path / "index.sqlite"))
    reg = jobs.Registry(s)
    inbox_dir = tmp_path / "INBOX"
    inbox_dir.mkdir()
    calls = []
    clock = Clock()
    box = inbox.Inbox(s, reg, lambda jp, who: calls.append((jp, who)) or "run-1", clock=clock)
    workspace.update_workspace(s, {"watch_folder": str(inbox_dir), "watch_enabled": True})

    class R:
        settings, registry, dir, started, now = s, reg, inbox_dir, calls, clock
        watcher = box

        @staticmethod
        def scan(times=2, step=4):
            """Enough passes (and fake seconds) for a file to be seen, found stable, and processed."""
            made = 0
            for _ in range(times):
                made += box.scan_once()
                clock.t += step
            return made

        @staticmethod
        def listing():
            return sorted(os.path.relpath(os.path.join(d, f), inbox_dir) for d, _s, fs in os.walk(inbox_dir) for f in fs)

    return R


# --------------------------------------------------------------------------- off by default, folder problems
def test_nothing_happens_until_a_person_turns_it_on(rig):
    workspace.update_workspace(rig.settings, {"watch_enabled": False})
    make_wav(str(rig.dir / "a.wav"))
    assert rig.scan() == 0 and rig.started == [] and rig.registry.all() == {}


def test_a_missing_folder_is_one_plain_sentence_not_a_crash(rig):
    workspace.update_workspace(rig.settings, {"watch_folder": str(rig.dir / "gone")})
    assert rig.scan() == 0
    st = rig.watcher.status()
    assert "could not be found" in st["error"] and st["watching"] is False
    assert sum(1 for e in st["recent"] if "could not be found" in e["message"]) == 1          # said once, not every pass


# --------------------------------------------------------------------------- a file must stop changing first
def test_a_file_still_being_copied_is_left_alone_until_it_has_been_still_for_the_waiting_period(rig):
    p = str(rig.dir / "copying.wav")
    make_wav(p)
    rig.watcher.scan_once()                                   # first sight
    rig.now.t += 2
    with open(p, "ab") as f:                                   # still growing
        f.write(b"\x00" * 64)
    rig.watcher.scan_once()
    rig.now.t += 2                                             # only 2 s since it last changed
    assert rig.watcher.scan_once() == 0 and rig.started == []
    assert rig.watcher.status()["waiting"] == 1
    rig.now.t += 2                                             # now 4 s unchanged
    assert rig.watcher.scan_once() == 1 and len(rig.started) == 1


def test_temporary_copy_files_are_never_touched(rig):
    make_wav(str(rig.dir / "big.wav.part"))
    make_wav(str(rig.dir / "~lock.wav"))
    assert rig.scan(times=3) == 0 and rig.registry.all() == {}
    assert rig.watcher.status()["recent"] == []                # not even a note: they are someone else's work in progress


# --------------------------------------------------------------------------- one recording, one job
def test_a_dropped_recording_becomes_a_job_and_the_chain_starts(rig):
    src = str(rig.dir / "2026-11-17_State_v_Stone_Bond_Hearing.wav")
    make_wav(src)
    before = os.stat(src)
    assert rig.scan() == 1
    (jp, who), = rig.started
    assert who == "VeriKat Inbox"
    files = JobFiles(jp)
    rec = read_json(files.record)
    pj = files.pipeline_job()
    assert rec["hearing_date"] == "2026-11-17" and rec["auto_pipeline"] is True
    assert "State v." in rec["title"] and "Stone" in rec["title"] and rec["hearing_type"] == "Bond Hearing"
    assert os.path.isfile(pj["audio"]) and os.path.dirname(pj["audio"]).startswith(os.path.dirname(jp))
    assert os.path.exists(files.p("expected_names.json")) and pj["asr_prompt"].startswith("Court hearing.")
    note = next(e for e in audit.entries(files) if e.get("note") == "Created from the watch folder")
    assert note["after"]["sha256"] == hashlib.sha256(open(src, "rb").read()).hexdigest()
    # the inbox itself is untouched
    after = os.stat(src)
    assert (after.st_size, after.st_mtime) == (before.st_size, before.st_mtime)
    assert rig.listing() == ["2026-11-17_State_v_Stone_Bond_Hearing.wav"]
    ev = rig.watcher.status()["recent"][0]
    assert ev["status"] == "imported" and "started transcription" in ev["message"]


def test_the_same_recording_never_makes_two_jobs_even_under_another_name_or_after_a_restart(rig):
    make_wav(str(rig.dir / "first.wav"))
    assert rig.scan() == 1
    make_wav(str(rig.dir / "copy_of_first.wav"))               # identical sound, different name
    make_wav(str(rig.dir / "Docket" / "again.wav"))             # and in a case folder
    assert rig.scan(times=3) == 0 and len(rig.started) == 1 and len(rig.registry.all()) == 1
    dup = [e for e in rig.watcher.status()["recent"] if e["status"] == "duplicate"]
    assert len(dup) == 2 and "already imported" in dup[0]["message"]
    # a new engine run (new watcher object, same saved state) still knows
    again = inbox.Inbox(rig.settings, rig.registry, lambda jp, w: rig.started.append((jp, w)), clock=rig.now)
    make_wav(str(rig.dir / "third.wav"))
    again.scan_once(); rig.now.t += 4
    assert again.scan_once() == 0 and len(rig.started) == 1


def test_a_different_recording_makes_a_second_job(rig):
    make_wav(str(rig.dir / "one.wav"), fill=b"\x00\x00")
    make_wav(str(rig.dir / "two.wav"), fill=b"\x01\x00")
    assert rig.scan(times=3) == 2 and len(rig.registry.all()) == 2


# --------------------------------------------------------------------------- not audio, not readable
def test_files_that_are_not_audio_are_ignored_with_a_visible_note_once(rig):
    (rig.dir / "notes.docx").write_bytes(b"PK\x03\x04junk")
    (rig.dir / "case.ftr").write_bytes(b"proprietary")
    assert rig.scan(times=3) == 0
    notes = [e for e in rig.watcher.status()["recent"] if e["status"] == "ignored"]
    assert len(notes) == 2 and "only audio files" in notes[0]["message"]


@pytest.mark.parametrize("name,content", [("empty.wav", b""), ("junk.wav", b"this is not a recording at all"),
                                          ("zeros.mp3", b"\x00" * 4096), ("text.m4a", b"hello world, not audio")])
def test_corrupt_audio_fails_closed_with_a_plain_sentence_and_makes_no_job(rig, name, content):
    (rig.dir / name).write_bytes(content)
    assert rig.scan(times=3) == 0 and rig.started == [] and rig.registry.all() == {}
    ev = next(e for e in rig.watcher.status()["recent"] if e["file"] == name) if content else None
    if content:                                                # an empty file is left to finish copying, not judged
        assert ev["status"] == "failed" and "could not be read as audio" in ev["message"]
        assert "Traceback" not in ev["message"] and "\n" not in ev["message"]


def test_a_start_failure_keeps_the_job_and_says_so(rig):
    def boom(jp, who):
        raise RuntimeError("the pipeline script could not be found on this PC; check Settings.")
    rig.watcher.enqueue = boom
    make_wav(str(rig.dir / "x.wav"))
    assert rig.scan() == 1 and len(rig.registry.all()) == 1                       # the recording is safe in a job
    ev = rig.watcher.status()["recent"][0]
    assert ev["status"] == "failed" and "transcription could not be started" in ev["message"]


def test_every_event_is_in_the_inbox_log_file(rig):
    make_wav(str(rig.dir / "a.wav"))
    (rig.dir / "n.txt").write_text("x")
    rig.scan(times=3)
    lines = [json.loads(x) for x in open(os.path.join(rig.settings.data_root, "inbox_log.jsonl"), encoding="utf-8")]
    assert {l["status"] for l in lines} == {"imported", "ignored"}


# --------------------------------------------------------------------------- moving processed files is opt-in
def test_finished_files_are_moved_only_when_the_setting_says_so(rig):
    workspace.update_workspace(rig.settings, {"watch_move_processed": True})
    make_wav(str(rig.dir / "done.wav"))
    assert rig.scan() == 1
    assert rig.listing() == [os.path.join("_processed", "done.wav")]
    assert rig.scan(times=3) == 0                                       # and the moved copy is not picked up again


# --------------------------------------------------------------------------- reading the file name
@pytest.mark.parametrize("rel,date,hearing,title_has", [
    ("2026-11-17_State_v_Stone_Bond_Hearing.mp3", "2026-11-17", "Bond Hearing", "State v. Stone"),
    ("11-17-2026 Motion to Suppress.wav", "2026-11-17", "Motion To Suppress", "Motion"),
    ("20261117_deposition_Vask.m4a", "2026-11-17", "Deposition", "Vask"),
    ("Vask Matter/status conference.wav", None, "Status Conference", "Vask Matter"),
    ("recording001.wav", None, None, "recording001"),
])
def test_case_details_are_read_off_the_file_and_folder_name_when_they_are_there(rel, date, hearing, title_has):
    h = inbox.parse_hints(rel)
    assert h["hearing_date"] == date and h["hearing_type"] == hearing
    assert title_has.lower() in (h["title"] or "").lower()


def test_an_impossible_date_is_left_blank_not_guessed():
    assert inbox.parse_hints("2026-13-45_hearing.wav")["hearing_date"] is None
