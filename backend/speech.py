"""Local-only bounded plain-text synthesis for explicit IVR preview."""
import io
from pathlib import Path
import subprocess
import tempfile
import threading
import unicodedata
import wave
from typing import Literal
from pydantic import Field,field_validator
from config import StrictModel

MAX_TEXT=400
MAX_RAW=4_000_000
LOCK=threading.Lock()


class SpeechBusy(Exception):pass
class SpeechUnavailable(Exception):pass


class SpeechPreview(StrictModel):
    text:str=Field(min_length=1,max_length=MAX_TEXT)
    voice:Literal["en-us","en-gb","es"]="en-us"
    speed:int=Field(default=150,ge=120,le=180)

    @field_validator("text")
    @classmethod
    def plain_text(cls,v):
        v=unicodedata.normalize("NFC",v)
        if any(not (unicodedata.category(c)[0] in "LMN" or c in " .,!?-:;'’¿¡\n\r\t") for c in v):
            raise ValueError("Use plain greeting text, without markup or control characters")
        v=" ".join(v.split())
        if not v or len(v)>MAX_TEXT or len(v.split())>75:
            raise ValueError("Enter up to 400 characters and 75 words")
        return v


def convert(raw):
    # Python 3.12 is the pinned admin runtime. Use its PCM converter instead
    # of a separate codec process. Reject rather than truncate long messages.
    import audioop
    try:
        with wave.open(io.BytesIO(raw),"rb") as src:
            rate=src.getframerate();frames=src.getnframes()
            if (src.getnchannels(),src.getsampwidth(),src.getcomptype())!=(1,2,"NONE") or not 8000<=rate<=48000:
                raise ValueError("Unexpected synthesis output")
            if not 1<=frames<=60*rate:raise ValueError("Greeting must not exceed 60 seconds")
            pcm=src.readframes(frames)
            if len(pcm)!=frames*2:raise ValueError("Incomplete synthesis output")
        if rate!=8000:pcm,_=audioop.ratecv(pcm,2,1,rate,8000,None)
        if not 2<=len(pcm)<=960000:raise ValueError("Greeting must not exceed 60 seconds")
        target=io.BytesIO()
        with wave.open(target,"wb") as out:
            out.setparams((1,2,8000,0,"NONE","not compressed"));out.writeframes(pcm)
        return target.getvalue()
    except (wave.Error,EOFError,OverflowError,audioop.error) as exc:raise ValueError("Invalid synthesized audio") from exc


def synthesize(body):
    if not LOCK.acquire(blocking=False):raise SpeechBusy()
    try:
        with tempfile.TemporaryDirectory(prefix="pbx-voice-") as tmp:
            file=Path(tmp)/"preview.wav"
            try:
                subprocess.run(["/usr/bin/espeak-ng","--stdin","-b","1","-v",body.voice,
                    "-s",str(body.speed),"-w",str(file)],input=body.text.encode("utf-8"),
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,check=True)
                with file.open("rb") as f:raw=f.read(MAX_RAW+1)
            except (OSError,subprocess.SubprocessError) as exc:raise SpeechUnavailable() from exc
            if len(raw)>MAX_RAW:raise ValueError("Synthesis output too large")
            return convert(raw)
    finally:LOCK.release()
