"""Claude access for all agents: one structured-output call shape."""

from typing import Protocol, TypeVar

from pydantic import BaseModel

from .config import Settings

T = TypeVar("T", bound=BaseModel)


class MissingCredentialsError(RuntimeError):
    pass


class StructuredLLM(Protocol):
    def invoke(self, schema: type[T], system_prompt: str, user_prompt: str) -> T: ...


class ClaudeStructuredLLM:
    """Claude through LangChain with Claude's native JSON-schema structured output.

    `method="json_schema"` is required: the LangChain default (forced tool
    calling) is rejected by current Claude models, which do not accept a forced
    tool_choice. No temperature is sent; current models reject sampling params.
    """

    def __init__(self, settings: Settings):
        if settings.anthropic_api_key is None or not settings.anthropic_api_key.get_secret_value():
            raise MissingCredentialsError("ANTHROPIC_API_KEY is not set. Add it to .env to run this command.")
        from langchain_anthropic import ChatAnthropic

        self.model_name = settings.llm_model
        self._model = ChatAnthropic(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            api_key=settings.anthropic_api_key,
        )

    def invoke(self, schema: type[T], system_prompt: str, user_prompt: str) -> T:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._model.with_structured_output(schema, method="json_schema")
        result = runnable.invoke([SystemMessage(system_prompt), HumanMessage(user_prompt)])
        if not isinstance(result, schema):
            raise TypeError(f"Unexpected structured output type: {type(result).__name__}")
        return result
