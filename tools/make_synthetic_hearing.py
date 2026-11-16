"""Make a short, entirely fictional hearing for end-to-end pipeline tests.

    <any python> tools/make_synthetic_hearing.py <jobs_root>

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


if __name__ == "__main__":
    main(sys.argv[1])
