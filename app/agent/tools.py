from dataclasses import dataclass
from typing import Any, Callable

from app.agent.model_client import ToolCall, ToolDefinition

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]

class UnknownToolError(Exception):
    pass


@dataclass(frozen=True)
class RegisteredTool:
    definition: ToolDefinition
    handler: ToolHandler


class ToolRegistry:
    def __init__(self, registered_tools: list[RegisteredTool]) -> None:
        self._tools_by_name: dict[str, RegisteredTool] = {}
        for registered_tool in registered_tools:
            tool_name = registered_tool.definition.name
            if tool_name in self._tools_by_name:
                raise ValueError(f"Duplicate tool name: {tool_name}")
            self._tools_by_name[tool_name] = registered_tool

    def definitions(self) -> list[ToolDefinition]:
        return [registered_tool.definition for registered_tool in self._tools_by_name.values()]

    def execute(self, tool_call: ToolCall) -> dict[str, Any]:
        registered_tool = self._tools_by_name.get(tool_call.tool_name)
        if registered_tool is None:
            raise UnknownToolError(tool_call.tool_name)
        return registered_tool.handler(tool_call.arguments)