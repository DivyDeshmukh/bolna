"""Generate the caller's lines once, as WAV files, with a Cartesia voice that differs from the agent's.

Every before and after call plays these same files, so the only difference between the recordings is bolna's code.
Format: 16 kHz, 16-bit mono PCM, which bolna's transcriber expects on a web call (task_manager.py:2155-2157).

Run once from the repo root:
  .\\.venv\\Scripts\\python.exe demo\\make_caller_lines.py --voice <caller_voice_id>
"""

import argparse
import json
import os
import urllib.request
import wave
from pathlib import Path

from dotenv import load_dotenv

LINES = {
    # Moment A: the caller shares a hardship.
    "hardship": "I lost my job last month, and I really can't pay anything this week.",
    # Moment B: the agent will read an amount and an ID.
    "amount": "Okay. How much do I owe right now, and what is my loan ID?",
    # Both in one line, so the reply is soft and contains the amount: used for the interruption test.
    "hardship_amount": "I lost my job last month and I can't pay this week. How much is pending on my loan?",
    # Spoken over the agent's reply to interrupt it.
    "interrupt": "Wait, can I pay next week instead?",
    # After moment B: asks for a longer, ordinary reply, so the clip shows the voice back at normal speed (and the
    # caller cuts into it).
    "options": "Okay. And what are my options for paying it back?",
}

OUT_DIR = Path(__file__).parent / "caller_lines"


def synthesize(api_key, voice, text):
    body = {
        "model_id": "sonic-3.6",
        "transcript": text,
        "voice": {"mode": "id", "id": voice},
        "language": "en",
        # Raw PCM, wrapped in a WAV header below, so the header's sizes are always right.
        "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": 16000},
    }
    request = urllib.request.Request(
        "https://api.cartesia.ai/tts/bytes",
        data=json.dumps(body).encode("utf-8"),
        headers={"X-API-Key": api_key, "Cartesia-Version": "2024-06-10", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--voice", required=True, help="Cartesia voice id for the caller (not the agent's voice)")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.environ["CARTESIA_API_KEY"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, text in LINES.items():
        path = OUT_DIR / f"{name}.wav"
        if path.exists():  # keep recorded lines byte for byte: every before/after run must hear the same caller
            print(f"kept {path}")
            continue
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(synthesize(api_key, args.voice, text))
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
