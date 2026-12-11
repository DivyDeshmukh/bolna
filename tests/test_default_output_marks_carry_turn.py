"""Web-call (default handler) marks must carry turn_id and response_uid, as telephony marks do.

Interruption trimming (TaskManager.sync_history) finds the cut reply from the pending marks' turn_id and
response_uid. Without them it treats the interruption as having no evidence and keeps the whole reply in
history, including the part the caller never heard.
"""

import asyncio

from bolna.helpers.mark_event_meta_data import MarkEventMetaData
from bolna.output_handlers.default import DefaultOutputHandler


class FakeWebSocket:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(text)

    async def send_json(self, data):
        self.sent.append(data)


def _audio_packet(**meta):
    meta_info = {"type": "audio", "sequence_id": 1, "format": "pcm", **meta}
    return {"data": b"\x00\x00" * 480, "meta_info": meta_info}


def _post_marks(marks):
    return [data for data in marks.mark_event_meta_data.values() if data.get("type") != "pre_mark_message"]


def test_reply_marks_carry_turn_and_response():
    marks = MarkEventMetaData()
    handler = DefaultOutputHandler(websocket=FakeWebSocket(), is_web_based_call=True, mark_event_meta_data=marks)

    asyncio.run(handler.handle(_audio_packet(turn_id=1, response_uid="reply-1")))

    [mark] = _post_marks(marks)
    assert mark["turn_id"] == 1
    assert mark["response_uid"] == "reply-1"


def test_welcome_marks_still_have_no_turn():
    marks = MarkEventMetaData()
    handler = DefaultOutputHandler(websocket=FakeWebSocket(), is_web_based_call=True, mark_event_meta_data=marks)

    asyncio.run(handler.handle(_audio_packet(sequence_id=-1, message_category="agent_welcome_message")))

    [mark] = _post_marks(marks)
    assert mark["turn_id"] is None
    assert mark["response_uid"] is None
