"""Prompt-on vs prompt-off comparison (tools/prompt_compare.py) on hand-made fictional snapshots; no models."""
import copy
import json
import os
import sys

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import prompt_compare as pc  # noqa: E402
from test_gold_harness import _snapshot  # noqa: E402


def _write(tmp_path, name, snap):
    d = tmp_path / name
    d.mkdir()
    (d / "sample.json").write_text(json.dumps(snap))
    return str(d)


def test_a_name_the_prompt_put_in_is_found_and_whether_the_name_check_caught_it(tmp_path):
    on = _snapshot()
    on["prompt_off"] = False
    # the prompt pulled the expected surname into a place where the Court said something else
    on["lines"][2]["text"] = "The motion is granted. We are in Reyes."
    off = copy.deepcopy(_snapshot())
    off["prompt_off"] = True
    rows = pc.compare(_write(tmp_path, "on", on), _write(tmp_path, "off", off))
    r = rows[0]
    assert r["names_written_wrongly_on"] == 1 and r["names_written_wrongly_off"] == 0
    x = r["prompt_induced"][0]
    assert x["word"] == "reyes" and x["instead_of"] == "recess" and x["caught"] is False
    on["items"] = [{"kind": "name", "line_id": "part01.txt:4", "proposal": None}]
    (tmp_path / "on" / "sample.json").write_text(json.dumps(on))
    assert pc.compare(str(tmp_path / "on"), str(tmp_path / "off"))[0]["prompt_induced"][0]["caught"] is True


def test_the_two_folders_must_be_given_in_order(tmp_path):
    on, off = _snapshot(), _snapshot()
    on["prompt_off"], off["prompt_off"] = False, True
    try:
        pc.compare(_write(tmp_path, "a", off), _write(tmp_path, "b", on))
    except SystemExit as e:
        assert "prompt-on run" in str(e)
    else:
        raise AssertionError("swapped folders must be refused")
