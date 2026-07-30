from pathlib import Path

import pipeline


def test_manual_youtube_upload_instructions_include_output_and_studio_url():
    messages = []

    def emit(message: str, level: str = "info") -> None:
        messages.append((message, level))

    output_path = Path("output.mp4").resolve()

    pipeline.emit_manual_youtube_upload_instructions(emit, output_path)

    assert messages == [
        ("[+] Manual YouTube upload ready.", "success"),
        (f"   Video file: {output_path}", "info"),
        ("   Upload at: https://studio.youtube.com/", "info"),
        ("   Use the generated title, description, and keywords above.", "info"),
    ]
