import json

from app.agent.harness import HarnessLimits, StopReason, run_agent
from app.agent.model_client import FakeModelClient, ModelResponse, TokenUsage, ToolCall, ToolDefinition
from app.agent.tools import RegisteredTool, ToolRegistry

SYSTEM_PROMPT = "You resolve timesheet exceptions."


def text_response(text: str, tokens_per_side: int = 10) -> ModelResponse:
    return ModelResponse(
        text=text, tool_calls=(), usage=TokenUsage(tokens_per_side, tokens_per_side), model_name="fake-model"
    )


def tool_call_response(*tool_calls: ToolCall, tokens_per_side: int = 10) -> ModelResponse:
    return ModelResponse(
        text=None, tool_calls=tool_calls, usage=TokenUsage(tokens_per_side, tokens_per_side), model_name="fake-model"
    )


def clock_records_call(call_id: str = "call_1") -> ToolCall:
    return ToolCall(call_id=call_id, tool_name="get_clock_records", arguments={"employee_id": 7})


def build_registry(received_arguments: list[dict]) -> ToolRegistry:
    def get_clock_records(arguments: dict) -> dict:
        received_arguments.append(arguments)
        return {"records": [{"clock_in_at": "2026-11-27T09:00:00Z", "clock_out_at": None}]}

    def failing_tool(arguments: dict) -> dict:
        raise ValueError("database password is hunter2")

    return ToolRegistry(
        [
            RegisteredTool(
                ToolDefinition(
                    name="get_clock_records",
                    description="Look up an employee's clock records",
                    parameters_schema={
                        "type": "object",
                        "properties": {"employee_id": {"type": "integer"}},
                        "required": ["employee_id"],
                    },
                ),
                get_clock_records,
            ),
            RegisteredTool(
                ToolDefinition(name="failing_tool", description="Always fails", parameters_schema={"type": "object"}),
                failing_tool,
            ),
        ]
    )


def test_returns_text_when_model_needs_no_tools():
    fake_model = FakeModelClient([text_response("No adjustment needed.")])

    run_result = run_agent(fake_model, SYSTEM_PROMPT, "Is my shift correct?", build_registry([]))

    assert run_result.stop_reason == StopReason.COMPLETED
    assert run_result.final_text == "No adjustment needed."
    assert run_result.iterations == 1


def test_executes_tool_and_sends_result_back_to_model():
    received_arguments: list[dict] = []
    fake_model = FakeModelClient([tool_call_response(clock_records_call()), text_response("Missing clock-out found.")])

    run_result = run_agent(fake_model, SYSTEM_PROMPT, "I forgot to clock out", build_registry(received_arguments))

    assert received_arguments == [{"employee_id": 7}]
    second_request = fake_model.received_requests[1]
    assert [message.role for message in second_request] == ["user", "assistant", "tool"]
    tool_message = second_request[-1]
    assert tool_message.tool_call_id == "call_1"
    assert json.loads(tool_message.content)["ok"] is True
    assert run_result.total_usage == TokenUsage(20, 20)


def test_unknown_tool_is_reported_to_model_instead_of_crashing():
    hallucinated_call = ToolCall(call_id="call_1", tool_name="delete_all_shifts", arguments={})
    fake_model = FakeModelClient([tool_call_response(hallucinated_call), text_response("Sorry, retrying.")])

    run_result = run_agent(fake_model, SYSTEM_PROMPT, "Fix my shift", build_registry([]))

    tool_output = json.loads(fake_model.received_requests[1][-1].content)
    assert tool_output == {"ok": False, "error": "Unknown tool: delete_all_shifts"}
    assert run_result.stop_reason == StopReason.COMPLETED


def test_tool_exception_hides_internal_details_from_model():
    failing_call = ToolCall(call_id="call_1", tool_name="failing_tool", arguments={})
    fake_model = FakeModelClient([tool_call_response(failing_call), text_response("Tool failed.")])

    run_agent(fake_model, SYSTEM_PROMPT, "Fix my shift", build_registry([]))

    tool_message_content = fake_model.received_requests[1][-1].content
    assert "ValueError" in tool_message_content
    assert "hunter2" not in tool_message_content


def test_stops_after_max_iterations():
    endless_tool_calls = [tool_call_response(clock_records_call(f"call_{number}")) for number in range(3)]
    fake_model = FakeModelClient(endless_tool_calls)

    run_result = run_agent(
        fake_model, SYSTEM_PROMPT, "Fix my shift", build_registry([]), HarnessLimits(max_iterations=3)
    )

    assert run_result.stop_reason == StopReason.MAX_ITERATIONS
    assert run_result.final_text is None
    assert len(fake_model.received_requests) == 3


def test_stops_before_running_tools_when_token_budget_is_exceeded():
    received_arguments: list[dict] = []
    fake_model = FakeModelClient([tool_call_response(clock_records_call(), tokens_per_side=600)])

    run_result = run_agent(
        fake_model,
        SYSTEM_PROMPT,
        "Fix my shift",
        build_registry(received_arguments),
        HarnessLimits(max_total_tokens=1000),
    )

    assert run_result.stop_reason == StopReason.TOKEN_BUDGET_EXCEEDED
    assert received_arguments == []