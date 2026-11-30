import json
import logging
from dataclasses import dataclass
from enum import StrEnum

from app.agent.model_client import ConversationMessage, ModelClient, TokenUsage, ToolCall
from app.agent.tools import ToolRegistry, UnknownToolError

logger = logging.getLogger("app.agent")


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_ITERATIONS = "max_iterations"
    TOKEN_BUDGET_EXCEEDED = "token_budget_exceeded"


@dataclass(frozen=True)
class HarnessLimits:
    max_iterations: int = 8
    max_total_tokens: int = 50_000


@dataclass(frozen=True)
class AgentRunResult:
    stop_reason: StopReason
    final_text: str | None
    messages: tuple[ConversationMessage, ...]
    total_usage: TokenUsage
    iterations: int


def execute_tool_call(tool_call: ToolCall, tool_registry: ToolRegistry) -> ConversationMessage:
    try:
        tool_output = {"ok": True, "result": tool_registry.execute(tool_call)}
    except UnknownToolError:
        logger.warning("Model requested unknown tool", extra={"tool_name": tool_call.tool_name})
        tool_output = {"ok": False, "error": f"Unknown tool: {tool_call.tool_name}"}
    except Exception as error:
        logger.exception("Tool execution failed", extra={"tool_name": tool_call.tool_name})
        tool_output = {"ok": False, "error": f"Tool {tool_call.tool_name} failed with {type(error).__name__}"}
    return ConversationMessage(
        role="tool",
        content=json.dumps(tool_output, default=str),
        tool_call_id=tool_call.call_id,
    )


def run_agent(
    model_client: ModelClient,
    system_prompt: str,
    user_message: str,
    tool_registry: ToolRegistry,
    limits: HarnessLimits = HarnessLimits(),
) -> AgentRunResult:
    conversation = [ConversationMessage(role="user", content=user_message)]
    input_tokens_used = 0
    output_tokens_used = 0

    def build_result(stop_reason: StopReason, final_text: str | None, iterations: int) -> AgentRunResult:
        return AgentRunResult(
            stop_reason=stop_reason,
            final_text=final_text,
            messages=tuple(conversation),
            total_usage=TokenUsage(input_tokens_used, output_tokens_used),
            iterations=iterations,
        )

    for iteration_number in range(1, limits.max_iterations + 1):
        model_response = model_client.complete(system_prompt, list(conversation), tool_registry.definitions())
        input_tokens_used += model_response.usage.input_tokens
        output_tokens_used += model_response.usage.output_tokens
        conversation.append(
            ConversationMessage(role="assistant", content=model_response.text, tool_calls=model_response.tool_calls)
        )

        if not model_response.wants_tool_calls:
            return build_result(StopReason.COMPLETED, model_response.text, iteration_number)

        if input_tokens_used + output_tokens_used > limits.max_total_tokens:
            return build_result(StopReason.TOKEN_BUDGET_EXCEEDED, None, iteration_number)

        for tool_call in model_response.tool_calls:
            conversation.append(execute_tool_call(tool_call, tool_registry))

    return build_result(StopReason.MAX_ITERATIONS, None, limits.max_iterations)