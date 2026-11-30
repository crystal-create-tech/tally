import json
import logging
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ValidationError

from app.agent.model_client import ConversationMessage, ModelClient, TokenUsage, ToolCall
from app.agent.tools import SubmissionTool, ToolRegistry, UnknownToolError

logger = logging.getLogger("app.agent")


class StopReason(StrEnum):
    COMPLETED = "completed"
    SUBMITTED = "submitted"
    ENDED_WITHOUT_SUBMISSION = "ended_without_submission"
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
    submission: BaseModel | None = None


def problems_from_validation_error(validation_error: ValidationError) -> list[dict[str, str]]:
    return [
        {"field": ".".join(str(location_part) for location_part in error_detail["loc"]), "problem": error_detail["msg"]}
        for error_detail in validation_error.errors(include_url=False, include_input=False)
    ]


def rejected_message(tool_call: ToolCall, problems: list[dict[str, str]]) -> ConversationMessage:
    rejection_output = {
        "ok": False,
        "error": "Rejected. Fix these problems and call the tool again.",
        "validation_errors": problems,
    }
    return ConversationMessage(role="tool", content=json.dumps(rejection_output), tool_call_id=tool_call.call_id)


def execute_tool_call(tool_call: ToolCall, tool_registry: ToolRegistry) -> ConversationMessage:
    try:
        tool_output = {"ok": True, "result": tool_registry.execute(tool_call)}
    except UnknownToolError:
        logger.warning("Model requested unknown tool", extra={"tool_name": tool_call.tool_name})
        tool_output = {"ok": False, "error": f"Unknown tool: {tool_call.tool_name}"}
    except ValidationError as validation_error:
        return rejected_message(tool_call, problems_from_validation_error(validation_error))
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
    submission_tool: SubmissionTool | None = None,
) -> AgentRunResult:
    offered_tools = tool_registry.definitions()
    if submission_tool is not None:
        if submission_tool.definition.name in {tool_definition.name for tool_definition in offered_tools}:
            raise ValueError(f"Submission tool name clashes with a registered tool: {submission_tool.definition.name}")
        offered_tools = offered_tools + [submission_tool.definition]

    conversation = [ConversationMessage(role="user", content=user_message)]
    input_tokens_used = 0
    output_tokens_used = 0

    def build_result(
        stop_reason: StopReason,
        final_text: str | None,
        iterations: int,
        submission: BaseModel | None = None,
    ) -> AgentRunResult:
        return AgentRunResult(
            stop_reason=stop_reason,
            final_text=final_text,
            messages=tuple(conversation),
            total_usage=TokenUsage(input_tokens_used, output_tokens_used),
            iterations=iterations,
            submission=submission,
        )

    for iteration_number in range(1, limits.max_iterations + 1):
        model_response = model_client.complete(system_prompt, list(conversation), offered_tools)
        input_tokens_used += model_response.usage.input_tokens
        output_tokens_used += model_response.usage.output_tokens
        conversation.append(
            ConversationMessage(role="assistant", content=model_response.text, tool_calls=model_response.tool_calls)
        )

        if not model_response.wants_tool_calls:
            text_only_stop_reason = (
                StopReason.ENDED_WITHOUT_SUBMISSION if submission_tool is not None else StopReason.COMPLETED
            )
            return build_result(text_only_stop_reason, model_response.text, iteration_number)

        if input_tokens_used + output_tokens_used > limits.max_total_tokens:
            return build_result(StopReason.TOKEN_BUDGET_EXCEEDED, None, iteration_number)

        for tool_call in model_response.tool_calls:
            if submission_tool is not None and tool_call.tool_name == submission_tool.definition.name:
                try:
                    accepted_submission = submission_tool.schema_model.model_validate(tool_call.arguments)
                except ValidationError as validation_error:
                    conversation.append(rejected_message(tool_call, problems_from_validation_error(validation_error)))
                    continue
                business_problems = (
                    submission_tool.check_business_rules(accepted_submission)
                    if submission_tool.check_business_rules is not None
                    else []
                )
                if business_problems:
                    conversation.append(rejected_message(tool_call, business_problems))
                    continue
                conversation.append(
                    ConversationMessage(role="tool", content=json.dumps({"ok": True}), tool_call_id=tool_call.call_id)
                )
                return build_result(StopReason.SUBMITTED, model_response.text, iteration_number, accepted_submission)
            conversation.append(execute_tool_call(tool_call, tool_registry))

    return build_result(StopReason.MAX_ITERATIONS, None, limits.max_iterations)