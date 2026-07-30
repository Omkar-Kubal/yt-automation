class FakeCommunicate:
    calls = []

    def __init__(self, text: str, voice: str):
        self.text = text
        self.voice = voice
        FakeCommunicate.calls.append((text, voice))

    async def save(self, filename: str) -> None:
        FakeCommunicate.calls.append(("save", filename))


def test_edge_tts_provider_saves_audio_with_configured_voice(monkeypatch, tmp_path):
    import tts_provider

    output_file = tmp_path / "speech.mp3"
    monkeypatch.setenv("TTS_PROVIDER", "edge")
    monkeypatch.setenv("EDGE_TTS_VOICE", "en-IN-NeerjaNeural")
    monkeypatch.setattr(tts_provider.edge_tts, "Communicate", FakeCommunicate)

    tts_provider.tts("Hello India", voice="en_us_001", filename=str(output_file))

    assert FakeCommunicate.calls == [
        ("Hello India", "en-IN-NeerjaNeural"),
        ("save", str(output_file)),
    ]
