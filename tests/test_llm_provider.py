from __future__ import annotations

import json

import httpx

from persistent_team_agent.agent.llm import DeterministicFakeModel, OpenAICompatibleChatModel


def test_openai_compatible_provider_request_shape() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        content = json.dumps({"action": "reply", "reply": "hi"})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    model = OpenAICompatibleChatModel(
        httpx.Client(transport=httpx.MockTransport(handler)),
        base_url="https://llm.example.com/v1/",
        api_key="test-placeholder",
        model="demo-model",
    )
    result = model.complete([{"role": "user", "content": "hello"}])
    assert json.loads(result) == {"action": "reply", "reply": "hi"}
    assert seen["url"] == "https://llm.example.com/v1/chat/completions"
    assert seen["auth"] == "Bearer test-placeholder"
    body = seen["body"]
    assert isinstance(body, dict) and body["temperature"] == 0


def test_fake_model_is_deterministic() -> None:
    model = DeterministicFakeModel()
    messages = [
        {"role": "system", "content": "Authorized memory:\n- a\n\nRecent conversation:\n- (none)"},
        {"role": "user", "content": "what do you remember?"},
    ]
    outputs = {model.complete(messages) for _ in range(3)}  # type: ignore[arg-type]
    assert len(outputs) == 1
    assert json.loads(outputs.pop())["reply"] == "Here is what I know: a"
