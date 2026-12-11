"""Natural delivery through the real pipeline (the brief's rule 5: a reply split across chunks, and an interruption).

1. A fake LLM streams a soft reply whose cue is split across pieces ("[" + "soft ] ..."), through TaskManager's real
   generation loop. History must get clean text; the real Cartesia synthesizer must be sent the tags.
2. That reply is played through the real web-call output handler, the caller cuts in halfway, and TaskManager's real
   sync_history trims it. History must keep only a heard prefix, with no cue and no tags.
Both fail without the change: without the parser the cue reaches history; without the web-call mark fix
(output_handlers/default.py) the interrupted reply is never trimmed.
"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from bolna.agent_manager.task_manager import TaskManager
from bolna.helpers.conversation_history import ConversationHistory
from bolna.helpers.mark_event_meta_data import MarkEventMetaData
from bolna.llms.types import LatencyData, LLMStreamChunk
from bolna.output_handlers.default import DefaultOutputHandler
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer

# bolna's LLM wrappers cut at a space and drop it, so the pieces carry no edge spaces, and a marker can only be split
# where it has a space: "[ soft ]" arrives as "[" + "soft ] ...".
PIECES = ["[", "soft ] I'm really sorry to hear that.", "There's no pressure to sort it out", "today, take your time."]
CLEAN = "I'm really sorry to hear that. There's no pressure to sort it out today, take your time."
TURN, SEQ, UID = 6, 4, "reply-6"


def streaming_task_manager(generate):
    """As in tests/test_trace_log_timestamps.py: the real __do_llm_generation_impl with a fake LLM."""
    tm = TaskManager.__new__(TaskManager)
    tm.hangup_triggered = False
    tm.conversation_ended = False
    tm.stream = True
    tm.turn_based_conversation = False
    tm.language = "en"
    tm.llm_config = {"model": "fake"}
    tm.llm_latencies = SimpleNamespace(turn_latencies=[])
    tm.tools = {"input": MagicMock(reset_response_heard_by_user=MagicMock()), "llm_agent": MagicMock(generate=generate)}
    tm._stamp_llm_latency_dict = MagicMock()
    tm._inject_language_instruction = lambda messages: messages
    tm.prompt_transcript_due = lambda speculative=False: False
    tm.language_lock_reminder_due = lambda: False
    tm._TaskManager__process_stop_words = lambda data, meta_info: data
    tm._TaskManager__store_into_history = MagicMock()
    return tm


async def generate_soft_reply(messages, synthesize, meta_info):
    latency = LatencyData(sequence_id=SEQ, first_token_latency_ms=300.0)
    for i, piece in enumerate(PIECES):
        yield LLMStreamChunk(data=piece, end_of_stream=i == len(PIECES) - 1, latency=latency)


async def run_reply():
    """Returns (text stored into history, [(text, delivery notes)] handed to the synthesizer)."""
    tm = streaming_task_manager(generate_soft_reply)
    pushed = []

    async def handle_llm_output(next_step, text_chunk, should_bypass_synth, meta_info, *args, **kwargs):
        pushed.append((text_chunk, dict(meta_info.get("delivery") or {})))

    tm._handle_llm_output = handle_llm_output
    meta_info = {"llm_start_time": time.time(), "sequence_id": SEQ, "turn_id": TURN, "_non_fatal_errors": []}
    await TaskManager._TaskManager__do_llm_generation_impl(tm, [{"role": "user", "content": "I lost my job"}], meta_info, "synthesizer")
    stored = tm._TaskManager__store_into_history.call_args.args[2]
    return stored, pushed


async def test_split_cue_never_reaches_history_and_the_voice_gets_the_delivery():
    stored, pushed = await run_reply()

    assert stored.strip() == CLEAN  # history: clean words, the split cue stripped
    assert "soft" not in stored.lower() and "<" not in stored

    cartesia = CartesiaSynthesizer.__new__(CartesiaSynthesizer)
    cartesia.model = "sonic-3.6"
    sent = [cartesia._render_delivery(text, {"delivery": notes}) for text, notes in pushed if text]
    assert sent[0].startswith('<speed ratio="0.9"/><volume ratio="0.9"/>I\'m really sorry')  # no silence first
    assert all('<speed ratio="0.9"/><volume ratio="0.9"/>' in text for text in sent)  # every piece
    assert sum('<break time="200ms"/>' in text for text in sent) == 1  # once, after the first sentence
    assert not any("[" in text or "soft]" in text for text in sent)  # no cue reaches the voice


class FakeWebSocket:
    async def send_text(self, text):
        pass

    async def send_json(self, data):
        pass


class InputStub:
    last_heard_turn_id = None
    last_heard_response_uid = None
    response_heard_by_user = ""
    response_heard_by_response = {}
    response_heard_by_turn = {}


def one_second_of_audio():
    return b"\x01\x00" * 24000  # 24 kHz, 16-bit PCM: the web-call format


async def test_interrupted_soft_reply_keeps_only_a_heard_prefix_in_history():
    stored, _ = await run_reply()
    history = ConversationHistory()
    history.append_user(" I lost my job")
    history.append_assistant(stored, turn_id=TURN, response_uid=UID)

    # Play the reply through the real web-call output handler: 4 one-second chunks, each followed by a mark.
    marks = MarkEventMetaData()
    output = DefaultOutputHandler(websocket=FakeWebSocket(), is_web_based_call=True, mark_event_meta_data=marks)
    for _ in range(4):
        packet = {
            "data": one_second_of_audio(),
            "meta_info": {"type": "audio", "format": "pcm", "sequence_id": SEQ, "turn_id": TURN, "response_uid": UID},
        }
        await output.handle(packet)

    # The caller hears the first two chunks (their marks are echoed back), then cuts in.
    played = [mark_id for mark_id, data in marks.mark_event_meta_data.items() if data.get("type") != "pre_mark_message"]
    for mark_id in played[:2]:
        marks.fetch_data(mark_id)
    await output.handle_interruption()  # sends "clear" and moves the unplayed marks aside, as on a barge-in

    tm = TaskManager.__new__(TaskManager)
    tm.conversation_history = history
    tm.tools = {"input": InputStub()}
    tm.mark_event_meta_data = marks
    tm._turn_msg_map = {TURN: history.messages[-1]}
    tm._last_spoken_assistant = None
    tm._pending_assistant_history = {}
    await tm.sync_history(marks.fetch_cleared_mark_event_data().items(), time.time())

    kept = [m["content"] for m in history.messages if m.get("role") == "assistant"][0]
    assert kept and len(kept) < len(CLEAN)  # trimmed: the unplayed half is gone
    assert CLEAN.startswith(kept)  # a prefix of what was said, nothing invented
    assert "soft" not in kept.lower() and "<" not in kept  # no cue, no tags
