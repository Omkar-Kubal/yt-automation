import asyncio
import os

import edge_tts

from tiktokvoice import tts as tiktok_tts


DEFAULT_EDGE_VOICE = "en-IN-NeerjaNeural"


async def _edge_tts(text: str, filename: str) -> None:
    voice = os.getenv("EDGE_TTS_VOICE", DEFAULT_EDGE_VOICE).strip()
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(filename)


def tts(
    text: str,
    voice: str = "none",
    filename: str = "output.mp3",
    play_sound: bool = False,
) -> None:
    provider = os.getenv("TTS_PROVIDER", "edge").strip().lower()

    if provider == "tiktok":
        tiktok_tts(text, voice=voice, filename=filename, play_sound=play_sound)
        return

    asyncio.run(_edge_tts(text, filename))
