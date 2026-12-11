"""Step 7 listening test: what does Cartesia actually do with the controls we plan to use?

Each test case is sent to Cartesia the way bolna's CartesiaSynthesizer sends a reply:
the same websocket URL and API version, the same payload fields, one context per reply,
and one message per LLM piece, with a short gap between pieces as if they were streaming.
The audio of each case is saved as a WAV file, and a table is printed:
time to first audio, audio length, and any error Cartesia returned.

Audio length lets us check by numbers, not only by ear:
  01 vs 03  -> does an inline <speed> tag slow the speech at all?
  02 vs 03  -> does a tag in the first message carry over to later messages of the same context?
  11 vs 12  -> does <speed ratio="1.0"/> mean "the configured base speed" or "exactly 1.0"?

Run from the repo root (C:\\Users\\Divy\\Desktop\\bolna):
  .\\.venv\\Scripts\\python.exe demo\\cartesia_listening_test.py --voice <cartesia_voice_id>
"""

import argparse
import array
import asyncio
import base64
import json
import math
import os
import statistics
import time
import uuid
import wave
from pathlib import Path

import websockets
from dotenv import load_dotenv

from bolna.constants import CARTESIA_VOLUME_MODELS

SAMPLE_RATE = 24000  # PCM at 24 kHz: clear enough to judge by ear
BOLNA_API_VERSION = "2024-06-10"  # what cartesia_synthesizer.py:67 sends today
PIECE_GAP_SECONDS = 0.15  # roughly the time between two ~40-character LLM pieces


def soft(speed="0.9"):
    return f'<speed ratio="{speed}"/><volume ratio="0.9"/>'


REPLY = ["I'm so sorry to hear that. ", "There's no pressure today, ", "we can look at options together."]

BREAK = '<break time="300ms"/>'  # run 1: the 300 ms pause sounds right

LONG_TEXT = (
    "Thank you for calling about your loan account today. I have pulled up your details, and I can see the "
    "last payment we received was on the fifth of this month. Your next installment is due on the twentieth, "
    "and you can pay it online, at any branch, or through the mobile app, whichever is easiest for you."
)


def amount(speed):
    return (
        f'Your outstanding amount is <speed ratio="{speed}"/>one lakh twenty-four thousand five hundred rupees'
        '<speed ratio="1.0"/>, due on Friday.'
    )


def loan_id(speed):
    return f'Your loan ID is <speed ratio="{speed}"/>L N, 4 5 7, 2 2, 1 9<speed ratio="1.0"/>. Please keep it handy.'


# name -> (generation_config speed, [message per LLM piece])
# Run 1 cases dropped after listening: 0.85 soft (overdone), the "lac" spelling ("lakh" sounds right on this
# voice), the 0.85 amount span (too slow). Their run 1 results are in NOTES.md.
CASES = {
    # Reference and the gaps question: 01 is split into 3 pieces like a bolna reply, 01b is one message.
    "01_soft_reply_no_tags": (1.0, REPLY),
    "01b_reply_one_message": (1.0, ["".join(REPLY)]),
    # Carry-over question (measured): tag on the first piece only vs on every piece.
    "02_soft_tag_first_piece_only": (1.0, [soft() + REPLY[0], REPLY[1], REPLY[2]]),
    "03_soft_tag_every_piece": (1.0, [soft() + piece for piece in REPLY]),
    # Moment A candidates: 300 ms pause, then the pace of the later sentences at 0.9 or a lighter 0.95.
    "04_break_soft_090_every_piece": (1.0, [BREAK + soft() + REPLY[0], soft() + REPLY[1], soft() + REPLY[2]]),
    "04b_break_soft_090_first_piece_only": (1.0, [BREAK + soft() + REPLY[0], REPLY[1], REPLY[2]]),
    "04c_break_soft_095_first_piece_only": (1.0, [BREAK + soft("0.95") + REPLY[0], REPLY[1], REPLY[2]]),
    # Moment B: the "before" (raw digits), words without slowing, and the candidates.
    "06_amount_raw_digits": (1.0, ["Your outstanding amount is ₹1,24,500, due on Friday."]),
    "07_amount_words_lakh": (
        1.0,
        ["Your outstanding amount is one lakh twenty-four thousand five hundred rupees, due on Friday."],
    ),
    "09b_amount_lakh_slowed_090": (1.0, [amount("0.9")]),
    "10_id_commas_slowed_085": (1.0, [loan_id("0.85")]),
    "10b_id_commas_slowed_090": (1.0, [loan_id("0.9")]),
    "11a_base_speed_1_0_reference": (
        1.0,
        ["This sentence sets the pace. And this sentence should keep exactly the same pace."],
    ),
    "11_base_speed_1_2_reference": (
        1.2,
        ["This sentence sets the pace. And this sentence should keep exactly the same pace."],
    ),
    "12_base_speed_1_2_then_ratio_1_0": (
        1.2,
        ['This sentence sets the pace. <speed ratio="1.0"/>And this sentence should keep exactly the same pace.'],
    ),
    # Run 3: is <speed ratio> absolute, or a multiplier on the configured base speed? Run 2 (11/12) was too
    # close to call, so these use an extreme base (1.5) and a longer text. If 13b matches 13c, the ratio is
    # absolute; if 13b matches 13a, it multiplies the base.
    "13a_base_1_5_no_tag": (1.5, [LONG_TEXT]),
    "13b_base_1_5_ratio_1_0": (1.5, ['<speed ratio="1.0"/>' + LONG_TEXT]),
    "13c_base_1_0_no_tag": (1.0, [LONG_TEXT]),
    # Run 4: the extra pause after the first sentence of a soft reply (the assignment's example pauses after
    # "I'm really sorry to hear that."). Same recipe as 04; only the pause after "that." changes.
    "14a_soft_no_sentence_pause": (1.0, [BREAK + soft() + REPLY[0], soft() + REPLY[1], soft() + REPLY[2]]),
    "14b_soft_sentence_pause_150": (
        1.0,
        [BREAK + soft() + REPLY[0], '<break time="150ms"/>' + soft() + REPLY[1], soft() + REPLY[2]],
    ),
    "14c_soft_sentence_pause_200": (
        1.0,
        [BREAK + soft() + REPLY[0], '<break time="200ms"/>' + soft() + REPLY[1], soft() + REPLY[2]],
    ),
    "14d_soft_sentence_pause_300": (
        1.0,
        [BREAK + soft() + REPLY[0], '<break time="300ms"/>' + soft() + REPLY[1], soft() + REPLY[2]],
    ),
}


def payload(context_id, model, voice, language, speed, text):
    """The same fields as CartesiaSynthesizer.form_payload, for web audio (use_mulaw=False)."""
    generation_config = {"speed": speed}
    if model in CARTESIA_VOLUME_MODELS:  # bolna only sends volume for these models
        generation_config["volume"] = 1.0
    message = {
        "context_id": context_id,
        "model_id": model,
        "transcript": text,
        "language": language,
        "voice": {"mode": "id", "id": voice},
        "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": SAMPLE_RATE},
        "generation_config": generation_config,
    }
    if text:
        message["continue"] = True  # more pieces follow; the closing empty message has no "continue"
    return message


async def run_case(ws, model, voice, language, speed, pieces):
    """Send one reply as one context; collect its audio. Returns (audio, ms to first audio, errors)."""
    context_id = str(uuid.uuid4())
    audio = bytearray()
    errors = []
    started = time.perf_counter()
    first_audio_ms = None

    async def send():
        for piece in pieces:
            await ws.send(json.dumps(payload(context_id, model, voice, language, speed, piece)))
            await asyncio.sleep(PIECE_GAP_SECONDS)
        await ws.send(json.dumps(payload(context_id, model, voice, language, speed, "")))

    async def receive():
        nonlocal first_audio_ms
        while True:
            data = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
            if data.get("context_id") not in (None, context_id):
                continue
            if data.get("type") == "error" or data.get("error"):
                errors.append(str(data.get("error") or data))
                if data.get("done"):
                    return
                continue
            if data.get("data"):
                if first_audio_ms is None:
                    first_audio_ms = (time.perf_counter() - started) * 1000
                audio.extend(base64.b64decode(data["data"]))
            if data.get("done"):
                return

    await asyncio.gather(send(), receive())
    return bytes(audio), first_audio_ms, errors


def loudness_db(audio):
    """Average loudness (RMS) in dB below full scale: closer to 0 is louder. -inf for silence."""
    samples = array.array("h", audio[: len(audio) // 2 * 2])
    if not samples:
        return float("-inf")
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    return 20 * math.log10(rms / 32768) if rms else float("-inf")


def save_wav(path, audio):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)  # 16-bit samples
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(audio)


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--voice", required=True, help="Cartesia voice id (copy it from the Cartesia voice library)")
    # sonic-3-2025-10-27 was tried in run 1 and returned "Model sunsetted".
    parser.add_argument("--models", default="sonic-3.6", help="comma-separated model ids")
    parser.add_argument("--repeats", type=int, default=3, help="runs per case; the table shows the median")
    parser.add_argument("--api-version", default=BOLNA_API_VERSION, help="Cartesia-Version; default is bolna's")
    parser.add_argument("--language", default="en")
    parser.add_argument("--out", default="demo/out/listening")
    parser.add_argument("--only", default="", help="run only cases whose name contains this text")
    parser.add_argument("--label", default="", help="subfolder for this run's audio, e.g. run2, so runs don't mix")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.environ["CARTESIA_API_KEY"]
    host = os.getenv("CARTESIA_API_HOST", "api.cartesia.ai")
    url = f"wss://{host}/tts/websocket?api_key={api_key}&cartesia_version={args.api_version}"

    print(
        f"{'model':<12} {'case':<36} {'first audio':>11} {'length (median)':>16} {'range':>13} {'loudness':>9}  errors"
    )
    for model in [m.strip() for m in args.models.split(",") if m.strip()]:
        async with websockets.connect(url) as ws:
            for name, (speed, pieces) in CASES.items():
                if args.only and args.only not in name:
                    continue
                lengths, firsts, louds, all_errors = [], [], [], []
                for run in range(args.repeats):
                    audio, first_ms, errors = await run_case(ws, model, args.voice, args.language, speed, pieces)
                    all_errors.extend(errors)
                    if not audio:
                        continue
                    lengths.append(len(audio) / (2 * SAMPLE_RATE))
                    louds.append(loudness_db(audio))
                    if first_ms is not None:
                        firsts.append(first_ms)
                    if run == 0:  # keep the first run's audio for listening
                        save_wav(Path(args.out) / args.label / args.api_version / model / f"{name}.wav", audio)
                first = f"{statistics.median(firsts):.0f} ms" if firsts else "-"
                length = f"{statistics.median(lengths):.2f}s" if lengths else "0.00s"
                spread = f"{min(lengths):.2f}-{max(lengths):.2f}s" if lengths else "-"
                loud = f"{statistics.median(louds):.1f} dB" if louds else "-"
                errors_text = "; ".join(sorted(set(all_errors))) or "-"
                print(f"{model:<12} {name:<36} {first:>11} {length:>16} {spread:>13} {loud:>9}  {errors_text}")


if __name__ == "__main__":
    asyncio.run(main())
