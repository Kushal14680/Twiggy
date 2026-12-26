import asyncio
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sse_starlette import EventSourceResponse, JSONServerSentEvent, ServerSentEvent

from . import genie
from .api import UserID, source_ip
from .security import rate_allowed

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/genie")


class Message(BaseModel):
    text: Annotated[str, Field(max_length=1500)] = ""
    action: Literal["preview", "approve", "dismiss", "clear_limit", "clear_restrictions"] | None = None
    presented_id: Annotated[str, Field(max_length=64)] | None = None

    @model_validator(mode="after")
    def validate_turn(self):
        self.text = self.text.strip()
        if bool(self.text) == bool(self.action):
            raise ValueError("Send a user message or a checkout action.")
        return self


@router.get("/conversation")
def conversation(user_id: UserID):
    return genie.conversation(user_id)


@router.post("/chat")
async def chat(payload: Message, user_id: UserID, request: Request):
    if payload.text and not await asyncio.to_thread(rate_allowed, "chat", source_ip(request), 180):
        raise HTTPException(429, "Too many Genie turns. Try again later.")
    queue = asyncio.Queue(maxsize=32)
    end = object()

    async def emit(kind, data):
        event = ServerSentEvent(event=kind, data="null") if data is None else JSONServerSentEvent(event=kind, data=data)
        await queue.put(event)

    async def produce():
        try:
            await genie.turn(user_id, emit, **payload.model_dump())
        except asyncio.CancelledError:
            raise
        except genie.BusyTurn:
            await emit("error", "A Genie turn is already running. Try again when it finishes.")
        except Exception:
            logger.exception("Genie SSE failed")
            await emit("error", "The conversation couldn't be started.")
        await queue.put(end)

    async def consume():
        producer = asyncio.create_task(produce())
        try:
            while (event := await queue.get()) is not end:
                yield event
        finally:
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)

    return EventSourceResponse(consume(), ping=15, headers={"Cache-Control": "no-store"})
