import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable, List, Tuple

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from gpt_agent import api
from gpt_agent.agent import Agent, AgentFlow, contact_abstracta

USER = "user@example.com"
FULL_NAME = "Jane Doe"
QUESTION = "a question"


class FakeChatModel(BaseChatModel):
    """Answers with the given replies, in order, and streams their content as the real models do."""

    replies: List[Any]

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, *_: Any, **__: Any) -> ChatResult:
        raise NotImplementedError()

    async def _agenerate(self, messages: Any, stop: Any = None, run_manager: Any = None, **_: Any) -> ChatResult:
        reply = self.replies.pop(0)
        for token in reply.content.splitlines(keepends=True):
            await run_manager.on_llm_new_token(token)
            # AsyncIteratorCallbackHandler may lose a token that has not been read when the model ends
            await asyncio.sleep(0.01)
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _tool_call(name: str, **kwargs: Any) -> AIMessage:
    function_call = {"name": name, "arguments": json.dumps(kwargs)}
    return AIMessage(content="", additional_kwargs={"function_call": function_call})


@pytest.fixture(name="ask")
def ask_fixture(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Tuple[List[Tuple[str, str]], str]]:
    """Asks a question through the API and returns the events that the client gets and the stored answer."""
    # Sessions are stored in the working directory
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SYSTEM_PROMPT", "You are a test assistant.")
    monkeypatch.setitem(api.app.dependency_overrides, api.get_current_user, lambda: USER)
    client = TestClient(api.app)

    def ask(*replies: AIMessage) -> Tuple[List[Tuple[str, str]], str]:
        monkeypatch.setattr(Agent, "_build_llm", lambda _: FakeChatModel(replies=list(replies)))
        session_id = client.post("/sessions", json={"locales": ["en"]}).json()["id"]
        response = client.post(f"/sessions/{session_id}/questions", json={"question": QUESTION})
        question_file, = (tmp_path / "sessions" / session_id).glob("question-*.json")
        return _parse_events(response.text), json.loads(question_file.read_text())["answer"]

    return ask


def _parse_events(body: str) -> List[Tuple[str, str]]:
    ret = []
    for event in body.replace("\r\n", "\n").split("\n\n")[:-1]:
        fields = [line.split(": ", 1) for line in event.split("\n")]
        name = next((value for field, value in fields if field == "event"), "message")
        ret.append((name, "\n".join(value for field, value in fields if field == "data")))
    return ret


def test_flow_is_sent_and_stored_once(ask):
    flow = contact_abstracta.invoke({"full_name": FULL_NAME})
    assert AgentFlow.model_validate_json(flow).steps[2].value == FULL_NAME
    assert ask(_tool_call("contact_abstracta", full_name=FULL_NAME)) == ([("flow", flow)], flow)


@pytest.mark.parametrize("answer", [
    '{"steps":[{"action":"message"',
    '{"steps":[{"action":"unknown"}]}',
])
def test_invalid_flow_is_sent_once_as_text_and_logged(ask, caplog, answer):
    assert ask(_tool_call("clock"), AIMessage(content=answer)) == ([("message", answer)], answer)
    record, = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.getMessage() == "Error parsing agent response"
    assert record.exc_info


def test_streamed_answer_is_sent_once(ask):
    events, answer = ask(AIMessage(content="first\nsecond\nthird"))
    assert events == [("message", "first\n"), ("message", "second\n"), ("message", "third")]
    assert answer == "first\nsecond\nthird"


def test_answer_after_using_a_tool_is_sent_once(ask):
    assert ask(_tool_call("clock"), AIMessage(content="It is late")) == ([("message", "It is late")], "It is late")
