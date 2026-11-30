import json

from app.agent.model_client import FakeModelClient, ModelResponse, TokenUsage, ToolCall


def tool_calls_response(*tool_calls: ToolCall) -> ModelResponse:
    return ModelResponse(text=None, tool_calls=tool_calls, usage=TokenUsage(10, 10), model_name="fake-model")


def text_response(text: str) -> ModelResponse:
    return ModelResponse(text=text, tool_calls=(), usage=TokenUsage(10, 10), model_name="fake-model")


def submit_call(arguments: dict, call_id: str = "call_submit") -> ToolCall:
    return ToolCall(call_id=call_id, tool_name="submit_proposal", arguments=arguments)


def tool_output_sent_back(fake_model: FakeModelClient, request_index: int) -> dict:
    return json.loads(fake_model.received_requests[request_index][-1].content)