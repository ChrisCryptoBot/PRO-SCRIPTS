"""Make a short, entirely fictional hearing for end-to-end pipeline tests.

    <any python> tools/make_synthetic_hearing.py <jobs_root>
    <any python> tools/make_synthetic_hearing.py --gold <gold_dir>     (the 3-hearing synthetic gold set, M-8)

Speaks a fictional script with the two Windows voices (System.Speech, no network) and writes
<jobs_root>/Stone/2026-01-05_MOTION_TO_CONTINUE/  with  audio/hearing.wav, job.json, parts/,
index_spec.json and truth.json (what was really said, for assertions).

The drafted part files are deliberately imperfect, like a real first draft:
  * chatter before the case call is left out (the record starts at the case call)
  * one quiet State remark is missing entirely      -> the gaps sweep should find it
  * one quiet phrase is drafted as "(inaudible)"     -> recover should propose words
  * one State line is labeled UNIDENTIFIED (U:)     -> the speaker check should name it
"""
import json
import os
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

VOICE = {"C": "Microsoft David Desktop", "M": "Microsoft Zira Desktop"}

# (speaker, text, volume, pause_after_seconds, drafted_as)
#   drafted_as: None = draft it as spoken; "omit" = leave out of the draft;
#               "U" = draft under UNIDENTIFIED; "(inaudible)" = draft with this phrase replaced
SCRIPT = [
    ("M", "Is the next one ready? I think they are bringing him over now.", "medium", 1.0, "omit"),
    ("C", "Give me one second. Let me find the file.", "medium", 2.5, "omit"),
    ("C", "All right. This next matter is Number 99017-B, State of Texas versus Avery Stone.", "medium", 0.8, None),
    ("M", "Good morning, Your Honor. Marisol Reyes for the State of Texas.", "medium", 0.8, None),
    ("C", "Good morning. We are here on the State's motion for continuance. Ms. Reyes, it is your motion, so go ahead whenever you are ready.", "medium", 0.8, None),
    ("M", "Thank you, Judge. Our arresting officer, Officer Dale Whitcomb, is out on medical leave through the end of the month. He is the only witness who can lay the foundation for the video, and we cannot go forward without him.", "medium", 0.8, None),
    ("C", "When do you expect him back at work, and has anyone spoken with him directly about his schedule?", "medium", 0.8, None),
    ("M", "I spoke with him on Friday. He expects to return the first week of December.", "medium", 6.5, "U"),
    ("M", "Sorry, one moment, Judge. Let me pull up the calendar.", "x-soft", 6.0, "omit"),
    ("M", "We would ask for a setting in the second week of December.", "medium", 0.6, None),
    ("M", "Preferably a morning docket.", "x-soft", 1.0, ("Preferably a morning docket.", "(inaudible)")),
    ("C", "All right. The motion for continuance is granted. The case is reset to December the eighth at nine o'clock in the morning. Ms. Reyes, please let your officer know.", "medium", 0.8, None),
    ("M", "I will, Your Honor. Thank you.", "medium", 0.8, None),
    ("C", "We are in recess.", "medium", 3.0, None),
    ("M", "Do you want the next file now?", "medium", 1.5, "omit"),
]


def ssml(script):
    out = ['<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">']
    for spk, text, vol, pause, _ in script:
        out.append('<voice name="%s"><prosody volume="%s" rate="medium">%s</prosody></voice>'
                   % (VOICE[spk], vol, escape(text)))
        out.append('<break time="%dms"/>' % int(pause * 1000))
    out.append("</speak>")
    return "".join(out)


def speak_to_wav(ssml_text, wav):
    tmp = tempfile.mkdtemp(prefix="ps_tts_")
    sp = os.path.join(tmp, "s.xml")
    open(sp, "w", encoding="utf-8").write(ssml_text)
    ps = ("Add-Type -AssemblyName System.Speech;"
          "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,"
          "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono);"
          "$s.SetOutputToWaveFile('%s',$f);$s.SpeakSsml([IO.File]::ReadAllText('%s'));$s.Dispose()"
          % (wav.replace("'", "''"), sp.replace("'", "''")))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True, timeout=600)


def main(jobs_root):
    jd = os.path.join(jobs_root, "Stone", "2026-01-05_MOTION_TO_CONTINUE")
    for d in ("audio", "parts"):
        os.makedirs(os.path.join(jd, d), exist_ok=True)
    wav = os.path.join(jd, "audio", "hearing.wav")
    speak_to_wav(ssml(SCRIPT), wav)
    draft = []
    for spk, text, _, _, how in SCRIPT:
        if how == "omit":
            continue
        if isinstance(how, tuple):
            text = text.replace(how[0], how[1])
        draft.append("%s: %s" % ("U" if how == "U" else spk, text))
    draft.append("MARK: adjourn")
    open(os.path.join(jd, "parts", "part01.txt"), "w", encoding="utf-8", newline="\n").write("\n".join(draft) + "\n")
    job = {
        "job_id": "synthetic_stone_2026-01-05_continuance",
        "case": "State v. Avery Stone, Cause No. 99017-B",
        "audio": wav,
        "asr_prompt": "Court hearing. Judge, Ms. Reyes, Marisol Reyes, Officer Dale Whitcomb, State of Texas versus Avery Stone, Number 99017-B, Your Honor.",
        "body_minutes": [0, 9999],
        "out_docx": os.path.join(jd, "out", "JANUARY_05_2026_MOTION_TO_CONTINUE.docx"),
        "allow_placeholders": ["[________]", "[____]"],
        "labels": {"M": "MS. REYES:"},
        "speakers": {"names": {"C": "Judge", "M": "Reyes"}, "label_for": {}, "refs": {}},
        "front": {"1": "                  CAUSE NO. 99017-B", "2": "                      VOLUME 1",
                  "11": "               MOTION FOR CONTINUANCE", "13": "                    AVERY STONE"},
        "cert": {},
    }
    json.dump(job, open(os.path.join(jd, "job.json"), "w", encoding="utf-8"), indent=1)
    json.dump({"vol": "1", "date": "January 5th, 2026", "items": [["Proceedings Concluded", "adjourn"]]},
              open(os.path.join(jd, "index_spec.json"), "w", encoding="utf-8"), indent=1)
    json.dump({"script": [{"speaker": s, "text": t, "volume": v, "drafted_as": h if not isinstance(h, tuple) else "inaudible"}
                          for s, t, v, _, h in SCRIPT]},
              open(os.path.join(jd, "truth.json"), "w", encoding="utf-8"), indent=1)
    print(jd)


# --------------------------------------------------------------------------- the synthetic gold set (M-8)
# Three short, entirely fictional hearings for tools/gold_eval.py, each built line by line so the exact record times
# are known.  Each line: (speaker, words spoken by the voice, words in the verified transcript (None = same),
#                         volume, pause after in seconds, overlap: start this many seconds BEFORE the previous line ends)
# Lines before the case call are chatter (not in the record).
GOLD = {
    "crosstalk": {
        "case": "State v. Jordan Hill, Cause No. 99021-A", "cause": "99021-A", "hearing_type": "MOTION TO RESET",
        "names": ["Marisol Reyes", "Jordan Hill", "Hollis"],
        "lines": [
            ("M", "Are we on the next one already?", None, "medium", 1.5, 0),
            ("C", "This next matter is Number 99021-A, State of Texas versus Jordan Hill.", None, "medium", 0.8, 0),
            ("M", "Good morning, Your Honor. Marisol Reyes for the State.", None, "medium", 0.8, 0),
            ("C", "Good morning. We are here on the defense motion to reset. Ms. Reyes, what is the State's position?",
             None, "medium", 0.8, 0),
            ("M", "Judge, the State is opposed. This case has been reset three times already, and our witnesses have "
                  "been here every time.", None, "medium", 0.8, 0),
            ("C", "I understand, but the defense says the lab report only came in last week, and I am inclined to give "
                  "them some time to review it.", None, "medium", 0.2, 0),
            ("M", "Judge, if I may, the report was sent to them in August.", None, "medium", 0.8, 2.5),
            ("C", "Let me finish, please. I will give the defense two weeks, and no more resets after that.", None,
             "medium", 0.8, 0),
            ("M", "Understood, Your Honor.", None, "medium", 0.8, 0),
            ("C", "The case is reset to the fifteenth. We are in recess.", None, "medium", 2.0, 0),
        ]},
    "aside": {
        "case": "State v. Casey Lee, Cause No. 99022-B", "cause": "99022-B", "hearing_type": "PLEA",
        "names": ["Marisol Reyes", "Casey Lee"],
        "lines": [
            ("C", "Give me one second to pull the file.", None, "medium", 2.0, 0),
            ("C", "This next matter is Number 99022-B, State of Texas versus Casey Lee.", None, "medium", 0.8, 0),
            ("M", "Good morning, Your Honor. Marisol Reyes for the State. We are ready on the plea.", None, "medium",
             0.8, 0),
            ("C", "All right. Ms. Reyes, what is the agreed recommendation?", None, "medium", 0.8, 0),
            ("M", "Two years deferred adjudication, a five hundred dollar fine, and one hundred hours of community "
                  "service.", None, "medium", 5.5, 0),
            ("M", "Hold on, let me check the community service hours.", None, "x-soft", 5.5, 0),
            ("M", "Yes, Judge, one hundred hours is correct.", None, "medium", 0.8, 0),
            ("C", "Thank you. The Court accepts the plea agreement. We are in recess.", None, "medium", 2.0, 0),
        ]},
    "spelled": {
        "case": "State v. Riley Quinn, Cause No. 99023-C", "cause": "99023-C", "hearing_type": "MOTION SETTING",
        "names": ["Marisol Reyes", "Riley Quinn", "Dale Whitcomb"],
        "lines": [
            ("C", "This next matter is Number 99023-C, State of Texas versus Riley Quinn.", None, "medium", 0.8, 0),
            ("M", "Good morning, Judge. Marisol Reyes for the State.", None, "medium", 0.8, 0),
            ("C", "Ms. Reyes, please spell your last name for the record, since you are new to this court.", None,
             "medium", 0.8, 0),
            ("M", "Yes, Your Honor. Reyes, R, E, Y, E, S.", "Yes, Your Honor. Reyes, R-E-Y-E-S.", "medium", 0.8, 0),
            ("C", "Thank you. And the officer's name on the report?", None, "medium", 0.8, 0),
            ("M", "Officer Dale Whitcomb, W, H, I, T, C, O, M, B.", "Officer Dale Whitcomb, W-H-I-T-C-O-M-B.",
             "medium", 0.8, 0),
            ("C", "Thank you. The motion to suppress is set for hearing on the tenth. We are in recess.", None,
             "medium", 2.0, 0),
        ]},
}


def _speak_lines(lines, out_dir):
    """One wav per line, all in one PowerShell process (16 kHz mono PCM)."""
    items = []
    for n, (spk, said, _, vol, _, _) in enumerate(lines):
        x = ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US"><voice name="%s">'
             '<prosody volume="%s" rate="medium">%s</prosody></voice></speak>' % (VOICE[spk], vol, escape(said)))
        sp = os.path.join(out_dir, "l%02d.xml" % n)
        open(sp, "w", encoding="utf-8").write(x)
        items.append((sp, os.path.join(out_dir, "l%02d.wav" % n)))
    ps = ["Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,"
          "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono);"]
    for sp, wav in items:
        ps.append("$s.SetOutputToWaveFile('%s',$f);$s.SpeakSsml([IO.File]::ReadAllText('%s'));$s.SetOutputToNull();"
                  % (wav.replace("'", "''"), sp.replace("'", "''")))
    ps.append("$s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", "".join(ps)], check=True, capture_output=True, timeout=900)
    return [w for _, w in items]


def _mix(wavs, lines, out_wav, sr=16000):
    """Lay the lines on one timeline (pauses and overlaps as scripted); -> [(start_s, end_s)] per line."""
    import array
    import wave
    tracks = []
    for w in wavs:
        with wave.open(w, "rb") as f:
            a = array.array("h")
            a.frombytes(f.readframes(f.getnframes()))
            tracks.append(a)
    # trim each line's leading/trailing silence so the scripted pauses are the real ones
    def trim(a, thr=200):
        i, j = 0, len(a)
        while i < j and abs(a[i]) < thr:
            i += 1
        while j > i and abs(a[j - 1]) < thr:
            j -= 1
        return a[max(0, i - int(0.05 * sr)):min(len(a), j + int(0.05 * sr))]
    tracks = [trim(a) for a in tracks]
    t, spans, prev_end = 0.5, [], 0.5
    for a, ln in zip(tracks, lines):
        start = max(0.0, prev_end - ln[5]) if ln[5] else t
        end = start + len(a) / float(sr)
        spans.append((round(start, 2), round(end, 2)))
        prev_end = end
        t = max(t, end + ln[4])
    total = int((max(e for _, e in spans) + 1.0) * sr)
    mix = [0] * total
    for a, (s, _) in zip(tracks, spans):
        o = int(s * sr)
        for k, v in enumerate(a):
            mix[o + k] += v
    out = array.array("h", (max(-32768, min(32767, v)) for v in mix))
    with wave.open(out_wav, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(out.tobytes())
    return spans


def make_gold(out_root):
    """<out_root>/<name>/{hearing.wav, reference.txt, gold.json} for each fictional hearing in GOLD."""
    made = []
    for name, g in GOLD.items():
        d = os.path.join(out_root, name)
        os.makedirs(d, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix="ps_gold_tts_")
        wavs = _speak_lines(g["lines"], tmp)
        spans = _mix(wavs, g["lines"], os.path.join(d, "hearing.wav"))
        call = next(i for i, ln in enumerate(g["lines"]) if "next matter" in ln[1])
        ref = ["%s: %s" % (ln[0], ln[2] or ln[1]) for ln in g["lines"][call:]]
        open(os.path.join(d, "reference.txt"), "w", encoding="utf-8", newline="\n").write("\n".join(ref) + "\n")
        json.dump({"title": "Synthetic %s" % name, "audio": "hearing.wav", "reference": "reference.txt",
                   "case": g["case"], "cause": g["cause"], "hearing_type": g["hearing_type"],
                   "hearing_date": "2026-01-05", "expected_names": g["names"],
                   "speakers": {"C": "Judge", "M": "Marisol Reyes"},
                   "record": [round(max(0.0, spans[call][0] - 0.3), 2), round(spans[-1][1] + 0.5, 2)],
                   "verified_by": "synthetic (the script is the ground truth)", "fictional": True,
                   "line_times": spans},
                  open(os.path.join(d, "gold.json"), "w", encoding="utf-8"), indent=1)
        made.append(d)
        print(d)
    return made


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--gold":
        make_gold(sys.argv[2])
    else:
        main(sys.argv[1])
