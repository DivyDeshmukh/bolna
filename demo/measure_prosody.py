"""Measure how each agent turn sounds, so "before vs after" is a table and not only an opinion.

For every agent_turn<N>.wav in the run folders written by demo/caller.py it prints:
- lead_ms:   silence at the start of the turn's audio, before the first word (the deliberate pause shows here);
- latency_ms: end of the caller's line to the agent's first word (from timings.json; empty for the welcome);
- wps:       pace, in words per second, from the first word's start to the last word's end;
- wps1:      pace of the first sentence only (the fair one for a hardship reply: whole-turn pace is pulled
             down by long IDs and sentence gaps);
- loud_db:   loudness of the spoken part (RMS in dBFS; closer to 0 is louder);
- pause1_ms: the gap after the first sentence (end of the word carrying . ? or !, to the next word's start).

Word timings come from Deepgram's prerecorded API, run on the audio the caller actually heard.

Run from the repo root, with one or more run folders:
  .\\.venv\\Scripts\\python.exe demo\\measure_prosody.py demo\\out\\calls\\before\\hardship\\run1 demo\\out\\calls\\after\\hardship\\run1
"""

import argparse
import json
import os
import urllib.request
import wave
from pathlib import Path

import numpy as np
from dotenv import load_dotenv


def words_with_times(path, api_key):
    request = urllib.request.Request(
        "https://api.deepgram.com/v1/listen?model=nova-3&language=en&punctuate=true",
        data=path.read_bytes(),
        headers={"Authorization": f"Token {api_key}", "Content-Type": "audio/wav"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read())
    return result["results"]["channels"][0]["alternatives"][0].get("words") or []


def read_samples(path):
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float64)
    return samples, rate


def loudness_db(samples, rate, start_s, end_s):
    part = samples[int(start_s * rate):int(end_s * rate)]
    if part.size == 0:
        return None
    rms = np.sqrt(np.mean(part ** 2))
    return round(20 * np.log10(max(rms, 1.0) / 32768.0), 1)


def first_sentence_pause_ms(words):
    for current, following in zip(words, words[1:]):
        if (current.get("punctuated_word") or "").rstrip().endswith((".", "?", "!")):
            return round((following["start"] - current["end"]) * 1000)
    return None


def first_sentence_wps(words):
    for index, word in enumerate(words):
        if (word.get("punctuated_word") or "").rstrip().endswith((".", "?", "!")):
            if index == 0:
                return None  # a one-word sentence ("Hello.") has no measurable pace
            duration = word["end"] - words[0]["start"]
            return round((index + 1) / duration, 2) if duration > 0 else None
    return None


def measure_turn(path, api_key):
    words = words_with_times(path, api_key)
    if not words:
        return None
    samples, rate = read_samples(path)
    start, end = words[0]["start"], words[-1]["end"]
    return {
        "lead_ms": round(start * 1000),
        "wps": round(len(words) / (end - start), 2) if end > start else None,
        "wps1": first_sentence_wps(words),
        "loud_db": loudness_db(samples, rate, start, end),
        "pause1_ms": first_sentence_pause_ms(words),
        "text": " ".join(word.get("punctuated_word") or word["word"] for word in words),
    }


def measure_run(run_dir, api_key):
    timings_path = run_dir / "timings.json"
    latency = {}
    if timings_path.exists():
        for record in json.loads(timings_path.read_text(encoding="utf-8")).get("turns", []):
            latency[record["turn"]] = record.get("first_word_latency_ms")

    print(f"\n=== {run_dir}")
    print(f"{'turn':<6}{'lead_ms':>8}{'latency_ms':>12}{'wps':>7}{'wps1':>7}{'loud_db':>9}{'pause1_ms':>11}  text")
    for wav in sorted(run_dir.glob("agent_turn*.wav"), key=lambda p: int(p.stem.replace("agent_turn", ""))):
        if wav.stat().st_size <= 44:
            continue
        turn = int(wav.stem.replace("agent_turn", ""))
        row = measure_turn(wav, api_key)
        if row is None:
            print(f"{turn:<6}(no words recognised)")
            continue
        show = lambda value: "-" if value is None else str(value)
        print(
            f"{turn:<6}{show(row['lead_ms']):>8}{show(latency.get(turn)):>12}{show(row['wps']):>7}{show(row['wps1']):>7}"
            f"{show(row['loud_db']):>9}{show(row['pause1_ms']):>11}  {row['text']}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dirs", nargs="+", help="run folders written by demo/caller.py")
    args = parser.parse_args()
    load_dotenv()
    api_key = os.environ["DEEPGRAM_AUTH_TOKEN"]
    for run_dir in args.run_dirs:
        measure_run(Path(run_dir), api_key)


if __name__ == "__main__":
    main()
