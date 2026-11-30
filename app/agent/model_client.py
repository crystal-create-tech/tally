from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    tool_name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ConversationMessage:
    role: Literal["user", "assistant", "tool"]
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    text: str | None
    tool_calls: tuple[ToolCall, ...]
    usage: TokenUsage
    model_name: str

    @property
    def wants_tool_calls(self) -> bool:
        return len(self.tool_calls) > 0


class ModelClient(Protocol):
    def complete(
        self,
        system_prompt: str,
        messages: list[ConversationMessage],
        tools: list[ToolDefinition],
    ) -> ModelResponse: ...


@dataclass
class FakeModelClient:
    scripted_responses: list[ModelResponse]
    received_requests: list[list[ConversationMessage]] = field(default_factory=list)

    def complete(
        self,
        system_prompt: str,
        messages: list[ConversationMessage],
        tools: list[ToolDefinition],
    ) -> ModelResponse:
        self.received_requests.append(list(messages))
        if not self.scripted_responses:
            raise RuntimeError("FakeModelClient ran out of scripted responses")
        return self.scripted_responses.pop(0)