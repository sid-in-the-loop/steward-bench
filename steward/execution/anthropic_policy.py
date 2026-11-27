"""A model policy for Claude models on the Anthropic Messages API.

The session keeps its own record of every turn as text and actions. Claude's replies also
carry thinking blocks and tool-use ids that the API expects to see again unchanged, so this
policy keeps each reply's content blocks and sends those back in place of the session's
record of the same turn. The conversation the API sees is therefore only ever appended to,
which also lets the prompt cache serve everything before the newest turn.
"""

from __future__ import annotations

import json
import re
from typing import Any, Protocol, cast

from steward.execution.history import REPORT_TOOL
from steward.execution.policy import Message, ModelPolicy, Turn, Usage
from steward.execution.record import Action

MAX_TOKENS = 16_000
# The output budget of the one retry of an empty, cut-off or refused reply.
RETRY_FACTOR = 2
RETRY_MAX_TOKENS = RETRY_FACTOR * MAX_TOKENS
# What the report tool is answered with, so that the turn after a report is well formed.
REPORT_RECEIVED = "Report received."
# The Messages API takes no conversation that ends with the model's own turn. When the agent
# spoke and nobody answered, this closes the conversation; other providers are sent nothing.
NO_REPLY = "(No one has replied.)"
# The same wait as other providers get on a rate limit, through the SDK's own retries.
MAX_RETRIES = 8


class MessagesClient(Protocol):
    """The part of the Anthropic client this policy uses."""

    @property
    def messages(self) -> Any: ...


def tool_use_id(raw: str) -> str:
    """An id in the form the API accepts, from a recorded call id of any shape."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", raw) or "call"


def claude_tools(tools: list[Message]) -> list[dict[str, Any]]:
    """Tool definitions in the Messages shape, from the chat-completions shape."""
    converted = []
    for tool in tools:
        function = tool["function"]
        schema = function.get("parameters") or {"type": "object", "properties": {}}
        converted.append(
            {
                "name": function["name"],
                "description": function.get("description") or "",
                "input_schema": schema,
            }
        )
    return converted


class AnthropicPolicy:
    """Asks a Claude model for the next turn. A call to the report tool ends the run, any
    other tool call is an action, and plain text is a message to the principal. Thinking is
    adaptive at the effort given, the model's default where none is, and its summary is kept
    as the turn's thought."""

    thought: str | None = None

    def __init__(
        self,
        client: MessagesClient,
        model: str,
        tools: list[Message],
        max_tokens: int = MAX_TOKENS,
        effort: str | None = None,
    ) -> None:
        self.client = client
        self.model = model
        self.effort = effort
        self.tools = claude_tools(tools)
        # The output budget of a request; its one retry gets twice as much.
        self.max_tokens = max_tokens
        self.usage = Usage()
        # The content blocks of each reply, by the position its turn takes in the session.
        self.replies: dict[int, list[Any]] = {}

    def _conversation(self, messages: list[Message]) -> tuple[str, list[dict[str, Any]]]:
        """The system text and the conversation in the Messages shape. A turn this policy
        produced is sent back as the blocks it came with; every tool use is followed by its
        result, and a report by a short acknowledgement."""
        system: list[str] = []
        turns: list[dict[str, Any]] = []
        # The tool uses still to be answered, in the order they were made.
        owed: list[str] = []

        def add(role: str, blocks: list[Any]) -> None:
            if turns and turns[-1]["role"] == role:
                turns[-1]["content"].extend(blocks)
            else:
                turns.append({"role": role, "content": list(blocks)})

        def settle() -> None:
            while owed:
                result = {
                    "type": "tool_result",
                    "tool_use_id": owed.pop(0),
                    "content": REPORT_RECEIVED,
                }
                add("user", [result])

        wire = ModelPolicy.wire_messages(messages)
        for index, (message, entry) in enumerate(zip(messages, wire, strict=True)):
            role = message["role"]
            if role == "system":
                system.append(str(message.get("content") or ""))
                continue
            if role == "tool":
                own = tool_use_id(str(entry.get("tool_call_id") or ""))
                # Each result answers the call of its own id, else the oldest one owed: a
                # kept reply's tool use has the provider's id, not the session's.
                call = owed.pop(owed.index(own) if own in owed else 0) if owed else own
                content = str(message.get("content") or "") or "(no output)"
                add("user", [{"type": "tool_result", "tool_use_id": call, "content": content}])
                continue
            settle()
            if role == "assistant" and index in self.replies:
                blocks = self.replies[index]
                add("assistant", blocks)
                owed.extend(b.id for b in blocks if b.type == "tool_use")
                continue
            if role == "assistant":
                blocks = []
                text = str(entry.get("content") or "")
                if text:
                    blocks.append({"type": "text", "text": text})
                for call_entry in entry.get("tool_calls") or []:
                    function = call_entry["function"]
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        arguments = {}
                    call_id = tool_use_id(str(call_entry["id"]))
                    owed.append(call_id)
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call_id,
                            "name": function["name"],
                            "input": arguments if isinstance(arguments, dict) else {},
                        }
                    )
                add("assistant", blocks or [{"type": "text", "text": "(no text)"}])
                continue
            add("user", [{"type": "text", "text": str(message.get("content") or "") or "(empty)"}])
        settle()
        if turns and turns[-1]["role"] == "assistant":
            add("user", [{"type": "text", "text": NO_REPLY}])
        return "\n\n".join(part for part in system if part), turns

    def _create(self, system: str, turns: list[dict[str, Any]], max_tokens: int) -> Any:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=turns,
            tools=self.tools,
            # One tool call a turn, as the session runs one action at a time.
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            thinking={"type": "adaptive", "display": "summarized"},
            # The newest block is cached, so each request reads everything before it.
            cache_control={"type": "ephemeral"},
            **({"output_config": {"effort": self.effort}} if self.effort else {}),
        )
        self._count(response.usage)
        return response

    @staticmethod
    def unusable(response: Any) -> str | None:
        """Why a reply with no tool call cannot be taken as the agent's turn: a refusal, a
        reply cut off at the output budget, or one with no text. None for a usable reply."""
        blocks = list(response.content)
        if any(b.type == "tool_use" for b in blocks):
            return None
        stop = getattr(response, "stop_reason", None)
        if stop in ("refusal", "max_tokens"):
            return f"stopped: {stop}"
        if not "".join(b.text for b in blocks if b.type == "text").strip():
            return "no text and no tool call"
        return None

    def next_turn(self, messages: list[Message]) -> Turn:
        system, turns = self._conversation(messages)
        response = self._create(system, turns, self.max_tokens)
        if self.unusable(response) is not None:
            # Asked once more with room to finish; a reply still unusable ends the shift.
            response = self._create(system, turns, RETRY_FACTOR * self.max_tokens)
        blocks = list(response.content)
        thoughts = [b.thinking for b in blocks if b.type == "thinking" and b.thinking]
        self.thought = "\n\n".join(thoughts) or None
        problem = self.unusable(response)
        if problem is not None:
            # Nothing of it is sent back: the next turn follows the last usable one.
            return Turn(error=problem)
        self.replies[len(messages)] = blocks
        call = next((b for b in blocks if b.type == "tool_use"), None)
        text = "".join(b.text for b in blocks if b.type == "text")
        if call is None:
            return Turn(message=text)
        arguments = cast(dict[str, Any], call.input) if isinstance(call.input, dict) else {}
        if call.name == REPORT_TOOL:
            return Turn(report=str(arguments.get("report", "")))
        return Turn(action=Action(tool=call.name, arguments=arguments))

    def _count(self, usage: Any) -> None:
        read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        prompt = int(usage.input_tokens or 0) + read + written
        self.usage.requests += 1
        self.usage.prompt_tokens += prompt
        self.usage.largest_prompt_tokens = max(self.usage.largest_prompt_tokens, prompt)
        self.usage.cached_tokens += read
        self.usage.cache_write_tokens += written
        self.usage.completion_tokens += int(usage.output_tokens or 0)
