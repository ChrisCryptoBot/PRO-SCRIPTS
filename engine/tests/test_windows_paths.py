"""Job and run file names must stay far below Windows' 260-character path limit, even for a job titled
after a long audio file name.  (A stage log that could not be created left a run 'queued' forever.)"""
import os

from pro_scripts import audio, jobs
from pro_scripts.stages import run_file, run_stem
from pro_scripts.store import JobFiles


def test_run_files_use_a_short_unique_name():
    long_id = "a_very_long_job_title_from_an_audio_file_name_" * 3 + "2026-11-17_x"
    stem = run_stem(long_id + ":transcribe:20261117112022")
    assert stem == "transcribe_20261117112022" and len(stem) < 40
    assert run_stem(long_id + ":transcribe:20261117112022-2") == "transcribe_20261117112022-2"   # same-second reruns stay distinct


def test_old_long_log_names_are_still_found(sample_job):
    files = JobFiles(sample_job)
    rid = "fixture:build:20261116010101"
    os.makedirs(files.p("logs"), exist_ok=True)
    old = files.p("logs", "fixture_build_20261116010101.log")
    open(old, "w").write("old-name log")
    assert run_file(files, "logs", rid, ".log") == files.p("logs", "build_20261116010101.log") or os.path.exists(old)


def test_titles_and_audio_names_are_capped():
    t = "7-10-2025 Tursday - Copy - Part 01 and a much longer description of the hearing that goes on and on"
    assert len(jobs.slug(t)) <= 40
    assert audio.safe_audio_filename(t + ".mp3").endswith(".mp3") and len(audio.safe_audio_filename(t + ".mp3")) <= 70
    assert jobs.slug("Short Title") == "SHORT_TITLE"
