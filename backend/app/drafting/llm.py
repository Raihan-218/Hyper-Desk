"""The only file that talks to the language model. To use another provider, replace OllamaModel."""

import json
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import ollama

from app.config import get_settings

# The model reads and writes at most this many tokens in one call.
CONTEXT = 4096
# No ticket can use more than this, whatever the email says.
MAX_TOKENS_PER_TICKET = 24_000
TIMEOUT_SECONDS = 120


class ModelError(Exception):
    """The model can't be reached, or its answer can't be used."""


class OutOfTokens(Exception):
    """The ticket reached MAX_TOKENS_PER_TICKET."""


@dataclass(frozen=True)
class Reply:
    data: dict[str, Any]
    input_tokens: int
    output_tokens: int


class LanguageModel(Protocol):
    """What the pipeline needs from a model. Tests use a fake one."""

    def ask(self, system: str, user: str, schema: dict[str, Any], max_output: int) -> Reply: ...


class OllamaModel:
    def __init__(self) -> None:
        settings = get_settings()
        self.name = settings.llm_model
        self._client = ollama.Client(host=settings.ollama_url, timeout=TIMEOUT_SECONDS)

    def ask(self, system: str, user: str, schema: dict[str, Any], max_output: int) -> Reply:
        # The schema limits what the model can write, but the model doesn't see it. Without this
        # line it sometimes writes only spaces until it is cut off.
        form = json.dumps(dict.fromkeys(schema["properties"], "..."))
        try:
            response = self._client.chat(
                model=self.name,
                messages=[
                    {"role": "system", "content": f"{system}\n\nAnswer with JSON: {form}"},
                    {"role": "user", "content": user},
                ],
                # Ollama only lets the model write JSON that fits this schema.
                format=schema,
                think=False,
                options={"temperature": 0, "num_ctx": CONTEXT, "num_predict": max_output},
            )
        except (ollama.ResponseError, ConnectionError, httpx.HTTPError) as error:
            raise ModelError(f"Ollama failed: {error}") from error
        if response.done_reason != "stop":
            raise ModelError(f"The answer was cut off after {response.eval_count} tokens.")
        try:
            data = json.loads(response.message.content or "")
        except json.JSONDecodeError as error:
            raise ModelError("The answer is not valid JSON.") from error
        return Reply(data, response.prompt_eval_count or 0, response.eval_count or 0)


class Meter:
    """Counts the tokens of one ticket and refuses a call that could go over the limit."""

    def __init__(self, model: LanguageModel) -> None:
        self._model = model
        self.input_tokens = 0
        self.output_tokens = 0

    def ask(
        self, system: str, user: str, schema: dict[str, Any], max_output: int
    ) -> dict[str, Any]:
        # A call can't use more than CONTEXT, so checking before it makes the limit a hard one.
        if self.input_tokens + self.output_tokens + CONTEXT > MAX_TOKENS_PER_TICKET:
            raise OutOfTokens
        reply = self._model.ask(system, user, schema, max_output)
        self.input_tokens += reply.input_tokens
        self.output_tokens += reply.output_tokens
        return reply.data
