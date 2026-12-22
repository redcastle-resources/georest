"""A scripted chat model for the chat tests: ADK accepts any BaseLlm."""
from typing import AsyncGenerator

from google.adk.models import BaseLlm, LlmResponse
from google.genai import types


class ScriptedLlm(BaseLlm):
    """Answers each model call with the next scripted reply: a string (text)
    or a dict ``{"call": name, "args": {...}}`` (a tool call). Records the
    requests it saw."""
    model: str = "scripted"
    script: list = []
    seen: list = []

    async def generate_content_async(self, llm_request, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        self.seen.append(llm_request)
        reply = self.script.pop(0) if self.script else "done"
        if isinstance(reply, dict):
            part = types.Part(function_call=types.FunctionCall(name=reply["call"], args=reply.get("args", {})))
        else:
            part = types.Part(text=reply)
        yield LlmResponse(content=types.Content(role="model", parts=[part]))
