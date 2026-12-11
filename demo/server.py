"""Local web-call server for the before/after recordings.

It reuses bolna's quickstart server unchanged (the same `POST /agent`, the same Redis store, the same local prompt
file) and adds one websocket route, `/webcall/v1/{agent_id}`, that starts a call on bolna's web-call path:
`AssistantManager(..., is_web_based_call=True)`.

Why a separate route: the quickstart's `/chat/v1/{agent_id}` route never passes `is_web_based_call`, so Cartesia
streams telephone audio (mu-law 8 kHz) that the default output handler labels and times as 24 kHz PCM
(task_manager.py:2387, output_handlers/default.py:46). On the web-call path the audio is 24 kHz PCM and mark
durations are right, which bolna's "what was heard" estimate after an interruption depends on.

Two things the web-call path needs that the quickstart route does not provide:
- a `recipient_data` dict in `context_data`, which `handle_init_event` updates (task_manager.py:9847);
- an `init` message from the client, which starts the welcome message (task_manager.py:1707, 9837).
  demo/caller.py sends it.

At the end of each call the conversation `messages` (bolna's transcript, built from its history,
task_manager.py:10830) are written to demo/out/transcripts/<tag>.json, so they can be compared with the audio.

Run from the repo root:
  .\\.venv\\Scripts\\python.exe -m uvicorn --app-dir demo server:app --port 5001
"""

import json
import os
import re
import sys
import traceback
from pathlib import Path

from fastapi import Query, WebSocket, WebSocketDisconnect

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "local_setup"))

from quickstart_server import app, logger, redis_client  # noqa: E402  (reuse the quickstart app as is)

from bolna.agent_manager.assistant_manager import AssistantManager  # noqa: E402
import bolna  # noqa: E402

logger.info(f"webcall demo: running bolna from {Path(bolna.__file__).parent}")  # proves which code a run used

# Overridable so a server running the untouched baseline (a git worktree) writes where demo/check_audio.py reads.
TRANSCRIPTS_DIR = Path(os.environ.get("DEMO_TRANSCRIPTS_DIR") or REPO_ROOT / "demo" / "out" / "transcripts")


def _safe_tag(tag):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", tag)[:100] or "call"


@app.websocket("/webcall/v1/{agent_id}")
async def webcall_endpoint(agent_id: str, websocket: WebSocket, tag: str = Query("call")):
    await websocket.accept()
    stored = await redis_client.get(agent_id)
    if not stored:
        logger.error(f"webcall: agent {agent_id} not found")
        await websocket.close()
        return
    agent_config = json.loads(stored)

    assistant_manager = AssistantManager(
        agent_config,
        websocket,
        agent_id,
        context_data={"recipient_data": {}},
        is_web_based_call=True,
    )
    try:
        async for _, task_output in assistant_manager.run(local=True):
            TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
            path = TRANSCRIPTS_DIR / f"{_safe_tag(tag)}.json"
            path.write_text(
                json.dumps({"messages": task_output.get("messages")}, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            logger.info(f"webcall: transcript written to {path}")
    except WebSocketDisconnect:
        pass
    except Exception as e:
        traceback.print_exc()
        logger.error(f"webcall: error in call {e}")
