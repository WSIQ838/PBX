"""Canonicalize administrator-provided, tightly bounded telephony WAV files."""
from __future__ import annotations
import base64
import binascii
import hashlib
import io
import wave
import struct

MAX_WAV_BYTES = 1_100_000
MAX_FRAMES = 480_000  # 60 seconds at 8 kHz
MAX_PROMPTS = 60


def canonical_prompt(encoded: str) -> tuple[str, bytes, float]:
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_WAV_BYTES:
            raise ValueError("greeting exceeds the permitted WAV size")
        with wave.open(io.BytesIO(raw), "rb") as reader:
            if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (1, 2, 8000, "NONE"):
                raise ValueError("greeting must be mono 8 kHz, 16-bit PCM WAV")
            count = reader.getnframes()
            if not 1 <= count <= MAX_FRAMES:
                raise ValueError("greeting must be no longer than 60 seconds")
            samples = reader.readframes(count)
            if len(samples) != count * 2:
                raise ValueError("incomplete WAV samples")
        output = io.BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            writer.writeframes(samples)
        data = output.getvalue()
        return "custom-" + hashlib.sha256(data).hexdigest(), data, count / 8000
    except (wave.Error, EOFError, binascii.Error, OverflowError, struct.error) as exc:
        raise ValueError("invalid PCM WAV greeting") from exc
