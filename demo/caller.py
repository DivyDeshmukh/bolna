"""Scripted caller for a bolna web call: the same input every run, so before and after can be compared.

What it does, like a browser or phone on a real call:
- Speaks into the call like a microphone: 20 ms frames of 16 kHz PCM, sent in real time, silence between lines.
- "Plays" the agent's audio on a playback clock (24 kHz PCM, bolna's web-call output rate). It never plays it out
  loud; it only keeps track of when each chunk would start and end.
- Sends each mark back when playback reaches it, as a phone does. That receipt tells bolna what was heard.
- On `clear` (bolna stopping its reply after an interruption) it drops the audio not yet played.
- Measures first-word latency: from the end of the caller's line to the first non-silent agent sample being played.
- Interrupts at an exact time into a reply, for the interrupted-turn record.

Saved per run (demo/out/calls/<label>/<scenario>/run<N>/):
- agent_turn<N>.wav: the agent's audio for each turn, as played (cut at an interruption). Turn 0 is the welcome.
- heard_until_onset.wav / heard_until_clear.wav (interrupt scenario): the interrupted reply as played until the
  caller started speaking / until bolna's `clear` arrived.
- conversation.wav: caller and agent on one timeline, the clip to listen to.
- timings.json: per-turn timings, and the tag under which demo/server.py saved bolna's transcript.

Run from the repo root (server running, agent created):
  .\\.venv\\Scripts\\python.exe demo\\caller.py --agent-id <id> --scenario hardship --label before
"""

import argparse
import asyncio
import base64
import json
import time
import wave
from pathlib import Path

import numpy as np
import websockets

IN_RATE = 16000  # caller audio bolna expects on a web call (task_manager.py:2155-2157)
OUT_RATE = 24000  # agent audio bolna sends on a web call (constants.WEBCALL_TTS_SAMPLE_RATE)
FRAME_SECONDS = 0.02
FRAME_BYTES = int(IN_RATE * FRAME_SECONDS) * 2
SILENCE_FRAME = bytes(FRAME_BYTES)
SPEECH_LEVEL = 500  # int16 amplitude above which a sample counts as speech, for first-word timing
QUIET_SECONDS = 2.0  # no new agent audio and nothing left to play for this long = the agent has finished its turn
TURN_TIMEOUT = 40.0

DEMO_DIR = Path(__file__).parent
LINES_DIR = DEMO_DIR / "caller_lines"

# Each step is one caller line. "interrupt_with" plays a second line that many seconds into the agent's reply.
SCENARIOS = {
    "hardship": [{"line": "hardship"}],
    "amount": [{"line": "amount"}],
    "conversation": [{"line": "hardship"}, {"line": "amount"}],
    "interrupt": [{"line": "hardship_amount", "interrupt_with": "interrupt"}],
    # The submitted clip: moment A, moment B, then an ordinary reply at normal speed that the caller cuts into.
    "full": [{"line": "hardship"}, {"line": "amount"}, {"line": "options", "interrupt_with": "interrupt"}],
}


def read_line(name):
    with wave.open(str(LINES_DIR / f"{name}.wav"), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (IN_RATE, 1, 2):
            raise ValueError(f"{name}.wav must be 16 kHz, mono, 16-bit")
        return wav.readframes(wav.getnframes())


def write_wav(path, pcm, rate):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)


class Call:
    def __init__(self, ws):
        self.ws = ws
        self.t0 = time.monotonic()
        self.mic_queue = []  # [name, pcm, index] waiting to be spoken
        self.caller_lines = []  # {"line", "start", "end", "pcm"} as actually spoken
        self.line_done = {}  # line index -> asyncio.Event
        self.line_counter = 0
        # 0 = welcome. +1 when a caller line ENDS: the agent's reply comes after it, while audio of a reply the
        # caller is talking over still belongs to the reply being interrupted.
        self.turn = 0
        self.chunks = []  # {"turn", "start", "pcm"} agent audio on the playback clock
        self.playback_end = 0.0
        self.last_audio_received = None
        self.last_speech_received = None
        self.pending_marks = []  # asyncio tasks that send a mark back when playback reaches it
        self.clears = []  # times bolna sent `clear`
        self.closed = False

    def now(self):
        return time.monotonic() - self.t0

    # ---- the caller's microphone -------------------------------------------------------------------------

    def say(self, name):
        index = self.line_counter
        self.line_counter += 1
        self.mic_queue.append([name, read_line(name), index])
        self.line_done[index] = asyncio.Event()
        return index

    async def microphone(self):
        next_tick = time.monotonic()
        current = None
        while not self.closed:
            if current is None and self.mic_queue:
                name, pcm, index = self.mic_queue.pop(0)
                current = {"line": name, "start": self.now(), "pcm": pcm, "index": index, "offset": 0}
            if current is not None:
                frame = current["pcm"][current["offset"] : current["offset"] + FRAME_BYTES]
                frame = frame.ljust(FRAME_BYTES, b"\x00")
                current["offset"] += FRAME_BYTES
            else:
                frame = SILENCE_FRAME
            await self.ws.send(json.dumps({"type": "audio", "data": base64.b64encode(frame).decode()}))
            if current is not None and current["offset"] >= len(current["pcm"]):
                current["end"] = self.now() + FRAME_SECONDS
                self.turn += 1
                self.caller_lines.append(current)
                self.line_done[current["index"]].set()
                current = None
            next_tick += FRAME_SECONDS
            await asyncio.sleep(max(0.0, next_tick - time.monotonic()))

    # ---- the caller's speaker ------------------------------------------------------------------------------

    async def _send_mark_at(self, name, at):
        await asyncio.sleep(max(0.0, at - self.now()))
        if not self.closed:
            try:
                await self.ws.send(json.dumps({"type": "mark", "name": name}))
            except websockets.exceptions.ConnectionClosed:
                pass

    async def speaker(self):
        async for raw in self.ws:
            message = json.loads(raw)
            kind = message.get("type")
            if kind == "audio" and message.get("data"):
                pcm = base64.b64decode(message["data"])
                start = max(self.now(), self.playback_end)
                self.playback_end = start + len(pcm) / 2 / OUT_RATE
                self.chunks.append({"turn": self.turn, "start": start, "pcm": pcm})
                self.last_audio_received = self.now()
                if self._audible(pcm):
                    # Silence (a deliberate pause) is not speech: a caller waits for words, not for bytes.
                    self.last_speech_received = self.now()
            elif kind == "mark":
                # Marks come in stream order, so a mark is reached when everything queued before it has played.
                task = asyncio.create_task(self._send_mark_at(message["name"], self.playback_end))
                self.pending_marks.append(task)
            elif kind == "clear":
                self.on_clear()

    def on_clear(self):
        cut = self.now()
        self.clears.append(cut)
        for task in self.pending_marks:
            if not task.done():
                task.cancel()  # unplayed audio is dropped; bolna clears its own mark records too
        self.pending_marks = []
        kept = []
        for chunk in self.chunks:
            if chunk["start"] >= cut:
                continue
            played = int((cut - chunk["start"]) * OUT_RATE) * 2
            if played < len(chunk["pcm"]):
                chunk["pcm"] = chunk["pcm"][:played]
            kept.append(chunk)
        self.chunks = kept
        self.playback_end = cut

    # ---- waiting ------------------------------------------------------------------------------------------

    async def wait_agent_done(self, since):
        """Wait until the agent has spoken after `since` and then gone quiet."""
        deadline = self.now() + TURN_TIMEOUT
        while self.now() < deadline:
            spoke = self.last_speech_received is not None and self.last_speech_received > since
            if spoke and self.now() > max(self.playback_end, self.last_audio_received) + QUIET_SECONDS:
                return True
            await asyncio.sleep(0.05)
        return False

    async def wait_reply_starts_playing(self, since):
        deadline = self.now() + TURN_TIMEOUT
        while self.now() < deadline:
            for chunk in self.chunks:
                if chunk["start"] >= since and self._audible(chunk["pcm"]):
                    return chunk["start"]  # the first words, not a leading pause
            await asyncio.sleep(0.01)
        return None

    @staticmethod
    def _audible(pcm):
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
        return bool(samples.size) and int(np.abs(samples.astype(np.int32)).max()) > SPEECH_LEVEL

    # ---- measurements -------------------------------------------------------------------------------------

    def turn_audio(self, turn, until=None):
        pcm = bytearray()
        for chunk in self.chunks:
            if chunk["turn"] != turn:
                continue
            data = chunk["pcm"]
            if until is not None:
                if chunk["start"] >= until:
                    break
                data = data[: int((until - chunk["start"]) * OUT_RATE) * 2]
            pcm += data
        return bytes(pcm)

    def first_word_time(self, turn):
        for chunk in self.chunks:
            if chunk["turn"] != turn:
                continue
            samples = np.frombuffer(chunk["pcm"][: len(chunk["pcm"]) // 2 * 2], dtype=np.int16)
            loud = np.nonzero(np.abs(samples.astype(np.int32)) > SPEECH_LEVEL)[0]
            if loud.size:
                return chunk["start"] + loud[0] / OUT_RATE
        return None

    def conversation_mix(self):
        end = max([c["start"] + len(c["pcm"]) / 2 / OUT_RATE for c in self.chunks] + [line["end"] for line in self.caller_lines] + [0])
        mix = np.zeros(int(end * OUT_RATE) + OUT_RATE, dtype=np.float64)
        for chunk in self.chunks:
            samples = np.frombuffer(chunk["pcm"][: len(chunk["pcm"]) // 2 * 2], dtype=np.int16).astype(np.float64)
            i = int(chunk["start"] * OUT_RATE)
            mix[i : i + samples.size] += samples
        for line in self.caller_lines:
            samples = np.frombuffer(line["pcm"], dtype=np.int16).astype(np.float64)
            resampled = np.interp(
                np.arange(0, samples.size, IN_RATE / OUT_RATE), np.arange(samples.size), samples
            )
            i = int(line["start"] * OUT_RATE)
            mix[i : i + resampled.size] += resampled
        return np.clip(mix, -32768, 32767).astype(np.int16).tobytes()


async def run_call(url, steps, interrupt_at, out_dir, tag):
    async with websockets.connect(url, max_size=None) as ws:
        call = Call(ws)
        mic = asyncio.create_task(call.microphone())
        speaker = asyncio.create_task(call.speaker())
        # The web-call path starts the welcome message on the client's init message (task_manager.py:9837).
        await ws.send(json.dumps({"type": "init", "meta_data": {"context_data": {}}}))
        await call.wait_agent_done(since=0.0)

        turns = []
        for step in steps:
            index = call.say(step["line"])
            await call.line_done[index].wait()
            line = call.caller_lines[-1]
            record = {"turn": call.turn, "line": step["line"], "line_start_s": line["start"], "line_end_s": line["end"]}
            if "interrupt_with" in step:
                reply_start = await call.wait_reply_starts_playing(since=line["end"])
                if reply_start is not None:
                    await asyncio.sleep(max(0.0, reply_start + interrupt_at - call.now()))
                    interrupted_turn = call.turn
                    onset = call.now()
                    second = call.say(step["interrupt_with"])
                    await call.line_done[second].wait()
                    second_line = call.caller_lines[-1]
                    record.update(
                        {
                            "reply_play_start_s": reply_start,
                            "interrupt_line": step["interrupt_with"],
                            "caller_onset_s": onset,
                        }
                    )
                    await call.wait_agent_done(since=second_line["end"])
                    record["clear_s"] = call.clears[-1] if call.clears else None
                    write_wav(out_dir / "heard_until_onset.wav", call.turn_audio(interrupted_turn, until=onset), OUT_RATE)
                    if record["clear_s"] is not None:
                        write_wav(
                            out_dir / "heard_until_clear.wav",
                            call.turn_audio(interrupted_turn, until=record["clear_s"]),
                            OUT_RATE,
                        )
                    turns.append(record)
                    turns.append(
                        {"turn": call.turn, "line": step["interrupt_with"], "line_start_s": second_line["start"], "line_end_s": second_line["end"]}
                    )
                    continue
            await call.wait_agent_done(since=line["end"])
            turns.append(record)

        await asyncio.sleep(1.0)
        call.closed = True
        mic.cancel()
        speaker.cancel()

    for record in turns:
        first = call.first_word_time(record["turn"])
        record["first_word_s"] = first
        record["first_word_latency_ms"] = round((first - record["line_end_s"]) * 1000) if first is not None else None
    for turn in range(call.turn + 1):
        write_wav(out_dir / f"agent_turn{turn}.wav", call.turn_audio(turn), OUT_RATE)
    write_wav(out_dir / "conversation.wav", call.conversation_mix(), OUT_RATE)
    (out_dir / "timings.json").write_text(json.dumps({"tag": tag, "turns": turns}, indent=2), encoding="utf-8")
    return turns


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), required=True)
    parser.add_argument("--label", required=True, help="e.g. before or after")
    parser.add_argument("--runs", type=int, default=1, help="calls to make; latency is compared over several")
    parser.add_argument("--interrupt-at", type=float, default=3.5, help="seconds into the reply to interrupt")
    parser.add_argument("--server", default="ws://localhost:5001")
    args = parser.parse_args()

    for run in range(1, args.runs + 1):
        tag = f"{args.label}_{args.scenario}_run{run}"
        out_dir = DEMO_DIR / "out" / "calls" / args.label / args.scenario / f"run{run}"
        url = f"{args.server}/webcall/v1/{args.agent_id}?tag={tag}"
        turns = await run_call(url, SCENARIOS[args.scenario], args.interrupt_at, out_dir, tag)
        print(f"{tag}: saved to {out_dir}")
        for record in turns:
            print(f"  turn {record['turn']} ({record['line']}): first-word latency {record['first_word_latency_ms']} ms")
        await asyncio.sleep(2.0)  # let the server finish the call and write the transcript


if __name__ == "__main__":
    asyncio.run(main())
