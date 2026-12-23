import asyncio
import base64
import json
import logging
import re
from time import monotonic
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect

from . import genie
from .api import check_origin
from .db import settings
from .security import COOKIE, identity, rate_allowed

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/genie")
AUDIO_RATE = 24000
CAPTURE_SECONDS = 35
STOP = object()
CLAUSE = re.compile(r"[.!?।,;:]\s+")
WORDS = re.compile(r"\s*(?:\S+\s+){5}")
STT_URL = "wss://api.deepgram.com/v1/listen?" + urlencode(
    [
        ("model", "nova-3"),
        ("language", "multi"),
        ("language_hint", "en-IN"),
        ("language_hint", "hi"),
        ("encoding", "linear16"),
        ("sample_rate", "16000"),
        ("channels", "1"),
        ("interim_results", "true"),
        ("punctuate", "true"),
        ("endpointing", "300"),
        ("smart_format", "true"),
    ]
)
TTS_URL = "wss://api.cartesia.ai/tts/websocket?cartesia_version=2026-08-14"


def chunks(buffer):
    """Emit complete clauses or word groups and retain the unfinished suffix."""
    ready = []
    while boundary := (CLAUSE.search(buffer) or WORDS.match(buffer)):
        if not buffer[: boundary.end()].strip():
            break
        part, buffer = buffer[: boundary.end()], buffer[boundary.end() :]
        ready.append(part)
    return ready, buffer


def speakable(text):
    return (
        text.replace("₹", "rupees ")
        .replace("×", " times ")
        .replace("**", "")
        .replace("`", "")
        .replace("\n", " ")
    )


async def transcribe(audio, emit):
    key = settings.deepgram_api_key.get_secret_value()
    parts = []
    async with connect(
        STT_URL, additional_headers={"Authorization": f"Token {key}"}, open_timeout=5
    ) as deepgram:

        async def receive():
            async for message in deepgram:
                event = json.loads(message)
                if event.get("type") != "Results":
                    continue
                transcript = event["channel"]["alternatives"][0].get("transcript", "").strip()
                if not transcript:
                    continue
                if event.get("is_final"):
                    parts.append(transcript)
                    await emit("caption", " ".join(parts))
                else:
                    await emit("caption", " ".join([*parts, transcript]))

        listener = asyncio.create_task(receive())
        try:
            async with asyncio.timeout(CAPTURE_SECONDS + 2):
                while (frame := await audio.get()) is not STOP:
                    await deepgram.send(frame)
            await deepgram.send(json.dumps({"type": "CloseStream"}))
            await asyncio.wait_for(listener, timeout=5)
        finally:
            if not listener.done():
                listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
    return " ".join(parts).strip()


async def synthesize(text_queue, send_audio, hindi):
    key = settings.cartesia_api_key.get_secret_value()
    async with connect(TTS_URL, additional_headers={"X-Api-Key": key}, open_timeout=6) as cartesia:
        context_id = str(uuid4())
        base = {
            "model_id": settings.cartesia_model,
            "voice": {"mode": "id", "id": settings.cartesia_voice_id},
            "output_format": {"container": "raw", "encoding": "pcm_s16le", "sample_rate": AUDIO_RATE},
            "language": "hi" if hindi else "en",
            "context_id": context_id,
            "max_buffer_delay_ms": 0,
        }

        async def send():
            while (part := await text_queue.get()) is not STOP:
                await cartesia.send(json.dumps({**base, "transcript": part, "continue": True}))
            await cartesia.send(json.dumps({**base, "transcript": "", "continue": False}))

        async def receive():
            async for message in cartesia:
                event = json.loads(message)
                if event.get("type") == "error":
                    raise RuntimeError("Cartesia failed to synthesize a reply")
                if event.get("context_id") != context_id:
                    continue
                if event.get("type") == "done":
                    return
                if event.get("type") == "chunk" and event.get("data"):
                    await send_audio(base64.b64decode(event["data"]))
            raise RuntimeError("Cartesia closed before finishing the reply")

        async with asyncio.TaskGroup() as group:
            group.create_task(send())
            group.create_task(receive())


async def reply(websocket, user_id, seq, audio, presented_id):
    async def emit(kind, data):
        await websocket.send_json({"type": kind, "data": data, "seq": seq})

    async def play(frame):
        await websocket.send_bytes(seq.to_bytes(4, "big") + frame)

    try:
        transcript = await transcribe(audio, emit)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Deepgram transcription failed")
        await emit("error", "Voice transcription is unavailable. Try again or type your message.")
        return
    if not transcript:
        await emit("error", "No speech was captured. Hold the microphone button and try again.")
        return
    await emit("transcript", transcript)
    text_queue = asyncio.Queue()
    buffer = ""

    async def speak():
        try:
            async with asyncio.timeout(75):
                await synthesize(text_queue, play, bool(genie.HINDI.search(transcript)))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Cartesia playback failed")
            await emit("voice_error", "Audio playback is unavailable. You can still read Genie’s reply.")

    async def relay(kind, data):
        nonlocal buffer
        await emit(kind, data)
        if kind == "delta":
            pieces, buffer = chunks(buffer + speakable(data))
            for part in pieces:
                text_queue.put_nowait(part)

    audio_task = asyncio.create_task(speak())
    try:
        await genie.turn(user_id, relay, text=transcript[:1500], presented_id=presented_id, spoken=True)
        if buffer.strip():
            text_queue.put_nowait(buffer if buffer.rstrip().endswith((".", "!", "?", "।")) else buffer + ".")
        text_queue.put_nowait(STOP)
        await audio_task
    except genie.BusyTurn:
        await emit("error", "Genie is finishing a turn. Try again in a moment.")
    finally:
        audio_task.cancel()
        await asyncio.gather(audio_task, return_exceptions=True)
        await emit("voice_end", None)


@router.websocket("/voice")
async def voice(websocket: WebSocket):
    try:
        check_origin(websocket)
    except HTTPException:
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get(COOKIE)
    if not (user_id := await asyncio.to_thread(identity, token, "session")):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    audio = None
    task = None
    seq = 0
    started = None

    async def stop():
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def emit(kind, data):
        await websocket.send_json({"type": kind, "data": data, "seq": seq})

    try:
        if not all(
            key.get_secret_value()
            for key in (settings.deepgram_api_key, settings.cartesia_api_key, settings.openai_api_key)
        ):
            await emit("error", "Set all three provider API keys to use voice.")
            await websocket.close(code=1008)
            return
        while True:
            message = await asyncio.wait_for(websocket.receive(), timeout=180)
            if message["type"] == "websocket.disconnect":
                break
            if frame := message.get("bytes"):
                if audio is not None and started is not None:
                    if monotonic() - started > CAPTURE_SECONDS or len(frame) > 16000 or audio.full():
                        await stop()
                        started = None
                        await emit("error", "Recording ended. Try a shorter message.")
                    else:
                        audio.put_nowait(frame)
                continue
            try:
                data = json.loads(message.get("text") or "{}")
            except (ValueError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
            if data.get("type") == "start":
                await stop()
                proposed = data.get("seq")
                if type(proposed) is not int or not 1 <= proposed <= 0xFFFFFFFF:
                    continue
                seq = proposed
                if not await asyncio.to_thread(identity, token, "session"):
                    await websocket.close(code=1008)
                    return
                ip = websocket.client.host if websocket.client else "unknown"
                if not await asyncio.to_thread(rate_allowed, "voice", ip, 90):
                    await emit("error", "Too many voice turns. Try again later.")
                    continue
                presented_id = data.get("presented_id")
                if not isinstance(presented_id, str) or len(presented_id) > 64:
                    presented_id = None
                audio = asyncio.Queue(maxsize=255)
                started = monotonic()
                task = asyncio.create_task(reply(websocket, user_id, seq, audio, presented_id))
            elif data.get("type") == "end" and started is not None and data.get("seq") == seq:
                started = None
                if not audio.full():
                    audio.put_nowait(STOP)
                else:
                    await stop()
                    await emit("error", "Recording ended. Try a shorter message.")
            elif data.get("type") == "interrupt":
                await stop()
                started = None
    except (WebSocketDisconnect, TimeoutError):
        pass
    finally:
        await stop()
