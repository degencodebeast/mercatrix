"""Fakes for the veto review (ticket 10): an Anthropic client double with `messages.with_raw_response.create`
(the SDK path the llm adapter uses, so `retries_taken` is known), and a helper that wires a proceed veto into
agent.build(). No key, no network."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest


def resp(stop: str, text: str, tin: int = 900, tout: int = 60) -> Any:
    """A Message-shaped reply with usage (thinking tokens would be inside output_tokens)."""
    return SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=tin, output_tokens=tout),
    )


def answer(verdict: str = "proceed", code: str = "ok", reason: str = "inputs agree") -> str:
    return json.dumps({"verdict": verdict, "code": code, "reason": reason})


@dataclass
class FakeRaw:
    """The SDK's raw response: parse() gives the Message; retries_taken counts the SDK retries before it."""

    message: Any
    retries_taken: int = 0

    def parse(self) -> Any:
        return self.message


@dataclass
class FakeMessages:
    """`replies` are served in order (the last one repeats). An Exception reply is raised."""

    replies: list[Any]
    retries_taken: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)
    on_call: Any = None  # a hook run inside the call (e.g. a feed moves while the review runs)

    @property
    def with_raw_response(self) -> FakeMessages:
        return self

    def create(self, **kw: Any) -> FakeRaw:
        self.calls.append(kw)
        if self.on_call is not None:
            self.on_call()
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        if isinstance(reply, BaseException):
            raise reply
        return FakeRaw(reply, self.retries_taken)


def client(*replies: Any, retries_taken: int = 0) -> tuple[Any, FakeMessages]:
    msgs = FakeMessages(list(replies), retries_taken)
    return SimpleNamespace(messages=msgs), msgs


def use_proceed_veto(monkeypatch: pytest.MonkeyPatch) -> FakeMessages:
    """agent.build() gets the real AnthropicVetoReviewer over a fake client that always says proceed: the veto
    review is real code with a fake at the external LLM port only (R92)."""
    from mercatrix import llm as llm_mod

    c, msgs = client(resp("end_turn", answer()))
    monkeypatch.setattr(llm_mod, "make_veto_llm", lambda p, secrets, store: llm_mod.AnthropicVetoReviewer(c))
    return msgs
