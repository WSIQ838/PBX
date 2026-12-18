"""Local-only bounded plain-text synthesis for explicit IVR preview."""
import io
from array import array
import sys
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


def downsample(pcm,rate):
    if rate==8000:return pcm
    samples=array("h");samples.frombytes(pcm)
    if sys.byteorder!="little":samples.byteswap()
    out=array("h")
    # Integrate each output sample's input interval. A weighted box filter
    # avoids dropping individual high-rate samples and keeps signed-16 bounds.
    for i in range(len(samples)*8000//rate):
        start,end=i*rate,(i+1)*rate
        at=start//8000
        weighted=0
        while at*8000<end:
            overlap=min(end,(at+1)*8000)-max(start,at*8000)
            weighted+=samples[at]*overlap
            at+=1
        out.append(weighted//rate)
    if sys.byteorder!="little":out.byteswap()
    return out.tobytes()


def convert(raw):
    # Reject rather than truncate long messages. No deprecated audioop
    # module, additional codec executable or external service is required.
    try:
        with wave.open(io.BytesIO(raw),"rb") as src:
            rate=src.getframerate();frames=src.getnframes()
            if (src.getnchannels(),src.getsampwidth(),src.getcomptype())!=(1,2,"NONE") or not 8000<=rate<=48000:
                raise ValueError("Unexpected synthesis output")
            if not 1<=frames<=60*rate:raise ValueError("Greeting must not exceed 60 seconds")
            pcm=src.readframes(frames)
            if len(pcm)!=frames*2:raise ValueError("Incomplete synthesis output")
        pcm=downsample(pcm,rate)
        if not 2<=len(pcm)<=960000:raise ValueError("Greeting must not exceed 60 seconds")
        target=io.BytesIO()
        with wave.open(target,"wb") as out:
            out.setparams((1,2,8000,0,"NONE","not compressed"));out.writeframes(pcm)
        return target.getvalue()
    except (wave.Error,EOFError,OverflowError) as exc:raise ValueError("Invalid synthesized audio") from exc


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
