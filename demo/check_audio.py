"""Check 3: what did the agent actually say? Transcribes the agent's played audio with Deepgram (a separate
speech-to-text pass, outside bolna) and compares it with what bolna stored.

For each run folder written by demo/caller.py it prints:
- each agent turn as transcribed from the audio, with any markup word found in it (rule: markup is never spoken);
- for the interrupt scenario: the words actually heard until the caller started speaking and until bolna's
  `clear`, next to the assistant message bolna kept in its transcript (rule: history holds only what was heard).

Run from the repo root:
  .\\.venv\\Scripts\\python.exe demo\\check_audio.py demo\\out\\calls\\before\\interrupt\\run1
"""

import argparse
import json
import os
import re
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

DEMO_DIR = Path(__file__).parent
TRANSCRIPTS_DIR = DEMO_DIR / "out" / "transcripts"

# Words that would mean markup was spoken. "break" and "soft" can be ordinary words too, so a hit means
# "listen to this turn", not automatically a failure.
MARKUP_WORDS = ["soft", "speed", "ratio", "volume", "break", "bracket", "less than", "greater than", "slash"]


def transcribe(path, api_key):
    request = urllib.request.Request(
        "https://api.deepgram.com/v1/listen?model=nova-3&language=en&punctuate=true",
        data=path.read_bytes(),
        headers={"Authorization": f"Token {api_key}", "Content-Type": "audio/wav"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read())
    return result["results"]["channels"][0]["alternatives"][0]["transcript"]


def markup_hits(text):
    lowered = text.lower()
    return [word for word in MARKUP_WORDS if re.search(rf"\b{re.escape(word)}\b", lowered)]


def check_run(run_dir, api_key):
    print(f"\n=== {run_dir}")
    timings = json.loads((run_dir / "timings.json").read_text(encoding="utf-8"))

    for wav in sorted(run_dir.glob("agent_turn*.wav")):
        if wav.stat().st_size <= 44:
            continue
        text = transcribe(wav, api_key)
        hits = markup_hits(text)
        print(f"{wav.stem}: {text}")
        if hits:
            print(f"  !! possible markup spoken: {hits}  (listen to this turn)")

    heard = {}
    for name in ("heard_until_onset", "heard_until_clear"):
        wav = run_dir / f"{name}.wav"
        if wav.exists() and wav.stat().st_size > 44:
            heard[name] = transcribe(wav, api_key)
            print(f"{name} (from the audio): {heard[name]}")

    transcript = TRANSCRIPTS_DIR / f"{timings['tag']}.json"
    if transcript.exists():
        messages = json.loads(transcript.read_text(encoding="utf-8")).get("messages") or []
        print("bolna transcript:")
        for message in messages:
            if message.get("role") in ("user", "assistant"):
                print(f"  {message['role']}: {message.get('content')}")
    else:
        print(f"(no bolna transcript at {transcript})")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dirs", nargs="+", help="run folders written by demo/caller.py")
    args = parser.parse_args()
    load_dotenv()
    api_key = os.environ["DEEPGRAM_AUTH_TOKEN"]
    for run_dir in args.run_dirs:
        check_run(Path(run_dir), api_key)


if __name__ == "__main__":
    main()
