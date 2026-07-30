import gpt
from pathlib import Path


class FakeOmniRouteResponse:
    headers = {"Content-Type": "application/json"}
    text = ""

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "choices": [
                {
                    "message": {
                        "content": "OmniRoute response",
                    },
                }
            ]
        }


class FakeOmniRouteStreamResponse:
    headers = {"Content-Type": "text/event-stream; charset=utf-8"}
    text = "\n".join(
        [
            'data: {"choices":[{"delta":{"role":"assistant"}}]}',
            'data: {"choices":[{"delta":{"content":"Omni"}}]}',
            'data: {"choices":[{"delta":{"content":"Route response"}}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
    )

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        raise ValueError("SSE responses are not JSON documents")


class FakeGeminiResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": "Gemini response",
                            }
                        ]
                    }
                }
            ]
        }


def test_generate_response_uses_omniroute_when_configured(monkeypatch):
    requests = []

    def fake_post(url: str, headers: dict, json: dict, timeout: float):
        requests.append(
            {
                "url": url,
                "headers": headers,
                "json": json,
                "timeout": timeout,
            }
        )
        return FakeOmniRouteResponse()

    monkeypatch.setenv("AI_PROVIDER", "omniroute")
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://localhost:20128/v1")
    monkeypatch.setenv("OMNIROUTE_API_KEY", "test-route-key")
    monkeypatch.setenv("OMNIROUTE_MODEL", "auto")
    monkeypatch.setattr(gpt.requests, "post", fake_post)

    result = gpt.generate_response("Write one sentence.", "")

    assert result == "OmniRoute response"
    assert requests == [
        {
            "url": "http://localhost:20128/v1/chat/completions",
            "headers": {
                "Authorization": "Bearer test-route-key",
                "Content-Type": "application/json",
            },
            "json": {
                "model": "auto",
                "messages": [{"role": "user", "content": "Write one sentence."}],
                "stream": False,
            },
            "timeout": 180.0,
        }
    ]


def test_generate_response_accepts_omniroute_sse_response(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "omniroute")
    monkeypatch.setattr(
        gpt.requests,
        "post",
        lambda *args, **kwargs: FakeOmniRouteStreamResponse(),
    )

    result = gpt.generate_response("Write one sentence.", "auto")

    assert result == "OmniRoute response"


def test_generate_vision_response_sends_contact_sheet(monkeypatch, tmp_path):
    image_path = tmp_path / "contact.jpg"
    image_path.write_bytes(b"jpeg-bytes")
    requests = []

    def fake_post(url: str, headers: dict, json: dict, timeout: float):
        requests.append(json)
        return FakeOmniRouteResponse()

    monkeypatch.setenv("AI_PROVIDER", "omniroute")
    monkeypatch.setattr(gpt.requests, "post", fake_post)

    result = gpt.generate_vision_response(
        "Score this Kids candidate.",
        [Path(image_path)],
        "auto/best-vision",
    )

    assert result == "OmniRoute response"
    content = requests[0]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "Score this Kids candidate."}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_generate_response_uses_gemini_when_configured(monkeypatch):
    requests = []

    def fake_post(url: str, headers: dict, json: dict, timeout: float):
        requests.append(
            {
                "url": url,
                "headers": headers,
                "json": json,
                "timeout": timeout,
            }
        )
        return FakeGeminiResponse()

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-flash-latest")
    monkeypatch.setattr(gpt.requests, "post", fake_post)

    result = gpt.generate_response("Write one sentence.", "")

    assert result == "Gemini response"
    assert requests == [
        {
            "url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
            "headers": {
                "Content-Type": "application/json",
                "X-goog-api-key": "test-gemini-key",
            },
            "json": {
                "contents": [
                    {
                        "parts": [
                            {
                                "text": "Write one sentence.",
                            }
                        ]
                    }
                ]
            },
            "timeout": 180.0,
        }
    ]


def test_generate_vision_response_uses_gemini_contact_sheet(monkeypatch, tmp_path):
    image_path = tmp_path / "contact.jpg"
    image_path.write_bytes(b"jpeg-bytes")
    requests = []

    def fake_post(url: str, headers: dict, json: dict, timeout: float):
        requests.append(json)
        return FakeGeminiResponse()

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_VISION_MODEL", "gemini-flash-latest")
    monkeypatch.setattr(gpt.requests, "post", fake_post)

    result = gpt.generate_vision_response(
        "Score this Kids candidate.",
        [Path(image_path)],
        "",
    )

    assert result == "Gemini response"
    parts = requests[0]["contents"][0]["parts"]
    assert parts[0] == {"text": "Score this Kids candidate."}
    assert parts[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert parts[1]["inline_data"]["data"]


def test_generate_vision_response_ignores_omniroute_route_for_gemini(
    monkeypatch, tmp_path
):
    image_path = tmp_path / "contact.jpg"
    image_path.write_bytes(b"jpeg-bytes")
    urls = []

    def fake_post(url: str, headers: dict, json: dict, timeout: float):
        urls.append(url)
        return FakeGeminiResponse()

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_VISION_MODEL", "gemini-flash-latest")
    monkeypatch.setattr(gpt.requests, "post", fake_post)

    result = gpt.generate_vision_response(
        "Score this Kids candidate.",
        [Path(image_path)],
        "auto/best-vision",
    )

    assert result == "Gemini response"
    assert urls == [
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
    ]
