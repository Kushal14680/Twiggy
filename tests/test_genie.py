import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from twiggy import genie, voice
from twiggy.profiles import stated_restrictions


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("order something spicy under 300, no peanuts", (True, 300)),
        ("bring it within thirty minutes", (False, None)),
        ("under three hundred rupees", (True, 300)),
        ("300 rupaye ke andar", (True, 300)),
        ("₹२५० के अंदर", (True, 250)),
        ("change the limit to ₹2,500.", (True, 2500)),
        ("clear my order limit", (True, None)),
        ("forget the 300 limit, order 10 masala dosas", (True, None)),
        ("clear the ₹300 spending limit, but keep it under ₹500", (True, 500)),
        ("₹300 limit hata do", (True, None)),
        ("don't clear my order limit", (False, None)),
        ("make it two", (False, None)),
        ("No more than 2 servings, please.", (False, None)),
        ("At most two portions under ₹500.", (True, 500)),
        ("₹300 tops.", (True, 300)),
        ("500 rupees max.", (True, 500)),
    ],
)
def test_stated_limit(text, expected):
    assert genie.stated_limit(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yes, go ahead.", True),
        ("Yes. Go ahead.", True),
        ("Yes, that looks good.", True),
        ("Yes, that looks good but change the quantity.", False),
        ("हाँ ऑर्डर कर दो।", True),
        ("हां, order कर दो.", True),
        ("Haan, order kar do!", True),
        ("Yes, but make it two.", False),
        ("No, don't order", False),
        ("yes?", False),
        ("yes, maybe", False),
    ],
)
def test_approval_phrases(text, expected):
    assert genie.is_approval(text) is expected


def test_order_restrictions_preserve_prior_exclusions():
    restrictions = stated_restrictions("I'm vegetarian. No peanuts, milk or eggs, and gluten-free.", None)
    assert restrictions == {"diet": "veg", "allergens": ["dairy", "egg", "gluten", "peanut"]}
    assert stated_restrictions("I'm not vegetarian and not allergic to soy.", None) is None
    assert stated_restrictions("Non-veg, please.", restrictions) == restrictions
    assert stated_restrictions("Jain please, without shrimp.", restrictions) == {
        "diet": "jain", "allergens": ["dairy", "egg", "gluten", "peanut", "shellfish"],
    }


def test_order_request_distinguishes_ordering_from_discovery():
    assert genie.ORDER_REQUEST.match("Get me a light Jain lunch")
    assert genie.ORDER_REQUEST.match("Please order three masala dosas")
    assert not genie.ORDER_REQUEST.match("Find me a light Jain lunch")
    assert not genie.ORDER_REQUEST.match("Get me my last order status")


def test_speech_chunking_keeps_partial_words():
    chunks, residual = voice.chunks("This is a short first spoken clause, then part")
    assert chunks == ["This is a short first spoken clause, "]
    assert residual == "then part"
    chunks, residual = voice.chunks("This phrase needs six complete words unfinished")
    assert chunks == ["This phrase needs six complete "]
    assert residual == "words unfinished"
    assert voice.chunks("The total is 2,") == ([], "The total is 2,")
    assert voice.chunks("  The total is 2,000 rupees ") == (["  The total is 2,000 rupees "], "")


@pytest.mark.parametrize(
    "text",
    ["Find one nearby", "Order from Chaat Hub 1, whatever they recommend", "Order a dosa from Chaat Hub 1"],
)
def test_model_streams_tools_and_carries_context(monkeypatch, text):
    calls = []
    tool_choices = []
    events = []

    class Output:
        def __init__(self, kind, **fields):
            self.type = kind
            self.__dict__.update(fields)

        def model_dump(self, **_):
            return self.__dict__

    search = Output(
        "function_call", name="search_restaurants", arguments='{"query":"dosa"}', call_id="call_1"
    )
    message = Output("message", role="assistant", content=[])

    class OpenAI:
        async def __aenter__(self):
            @asynccontextmanager
            async def stream(**kwargs):
                calls.append(list(kwargs["input"]))
                tool_choices.append(kwargs["tool_choice"])
                outputs = [search] if len(calls) == 1 else [message]

                class Reply:
                    async def __aiter__(self):
                        if outputs == [message]:
                            yield SimpleNamespace(type="response.output_text.delta", delta="I found ")
                            yield SimpleNamespace(type="response.output_text.delta", delta="a dosa.")

                    async def get_final_response(self):
                        return SimpleNamespace(output=outputs, usage=None)

                yield Reply()

            return SimpleNamespace(responses=SimpleNamespace(stream=stream))

        async def __aexit__(self, *_):
            pass

    class MCP:
        async def list_tools(self):
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(name=name, description="", input_schema={"type": "object"})
                    for name in ("search_restaurants", "place_order")
                ]
            )

        async def call_tool(self, name, args):
            assert name == "search_restaurants"
            assert args == {"query": "dosa"}
            return SimpleNamespace(structured_content={"restaurants": []})

    async def run():
        history = [{"role": "user", "content": "I like dosa."}, {"role": "assistant", "content": "Got it."}]

        async def emit(kind, value):
            events.append((kind, value))

        assert await genie.model_turn(
            MCP(),
            emit,
            "test",
            text,
            {"cart": {"items": []}},
            history,
            False,
            {},
            spoken=False,
        ) == ("", "I found a dosa.")
        first_choice = {"type": "function", "name": "search_restaurants"} if text.startswith("Order") else "auto"
        assert tool_choices == [first_choice, "auto"]
        assert calls[0][:2] == history
        assert calls[1][-1]["type"] == "function_call_output"
        assert [event[0] for event in events] == ["tool", "tool", "delta", "delta"]

    monkeypatch.setattr(genie, "AsyncOpenAI", lambda **_: OpenAI())
    asyncio.run(run())


@pytest.mark.parametrize("transcript", ["Yes, go ahead.", "हाँ ऑर्डर कर दो।"])
def test_voice_audio_can_start_before_agent_finishes(monkeypatch, transcript):
    async def run():
        wrote_audio = asyncio.Event()
        observed = []
        speaking = []

        async def transcribe(_, emit):
            await emit("caption", transcript)
            return transcript

        async def synthesize(queue, send_audio, hindi):
            assert hindi is bool(genie.HINDI.search(transcript))
            while (part := await queue.get()) is not voice.STOP:
                speaking.append(part)
                await send_audio(b"\0\0")

        async def turn(user_id, emit, *, text, presented_id, spoken):
            assert user_id == "user"
            assert text == transcript and presented_id == "shown-id" and spoken
            await emit("delta", "I can help with that request. ")
            await asyncio.wait_for(wrote_audio.wait(), timeout=1)
            await emit("delta", "Here is another sentence.")
            await emit("done", {"ok": True})

        class Socket:
            async def send_json(self, payload):
                observed.append(payload["type"])

            async def send_bytes(self, frame):
                assert frame[:4] == (123).to_bytes(4, "big")
                observed.append("audio")
                wrote_audio.set()

        monkeypatch.setattr(voice, "transcribe", transcribe)
        monkeypatch.setattr(voice, "synthesize", synthesize)
        monkeypatch.setattr(genie, "turn", turn)
        await voice.reply(Socket(), "user", 123, asyncio.Queue(), "shown-id")
        assert observed.index("audio") < observed.index("done")
        assert "".join(speaking) == "I can help with that request. Here is another sentence."

    asyncio.run(run())


def test_cartesia_continuation_frames(monkeypatch):
    async def run():
        sent = []

        class Cartesia:
            async def send(self, payload):
                import json

                sent.append(json.loads(payload))

            async def __aiter__(self):
                while not sent or sent[-1]["continue"]:
                    await asyncio.sleep(0)
                yield '{"type":"chunk","data":"AAA=","context_id":"' + sent[0]["context_id"] + '"}'
                yield '{"type":"done","context_id":"' + sent[0]["context_id"] + '"}'

        @asynccontextmanager
        async def connect(*_, **__):
            yield Cartesia()

        monkeypatch.setattr(voice, "connect", connect)
        monkeypatch.setattr(voice.settings, "cartesia_api_key", SecretStr("fake-key"))
        queue = asyncio.Queue()
        for part in ("The first clause. ", "The second clause.", voice.STOP):
            queue.put_nowait(part)
        audio = []

        async def play(frame):
            audio.append(frame)

        await voice.synthesize(queue, play, False)
        assert [frame["continue"] for frame in sent] == [True, True, False]
        assert len({frame["context_id"] for frame in sent}) == 1
        assert sent[0]["model_id"] == "sonic-3.5"
        assert audio == [b"\0\0"]

    asyncio.run(run())
