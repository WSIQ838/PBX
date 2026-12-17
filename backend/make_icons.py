"""Build original PBX P-monogram PNG assets with the standard library."""
from pathlib import Path
import struct,zlib
def chunk(name,data):
    return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data)&0xffffffff)
def icon(size):
    pixels=bytearray()
    for y in range(size):
        pixels.append(0)
        for x in range(size):
            X,Y=x/size,y/size
            # Simple high-contrast P monogram within the maskable safe area.
            stem=.33<=X<=.43 and .28<=Y<=.74
            top=.43<X<=.58 and .28<=Y<=.38
            middle=.43<X<=.58 and .48<=Y<=.58
            bowl=.57<X<=.67 and .30<=Y<=.56
            rgb=(245,250,255) if stem or top or middle or bowl else (16,27,44)
            pixels.extend(rgb)
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",size,size,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(bytes(pixels),9))+chunk(b"IEND",b"")
if __name__=="__main__":
    for n in (192,512): (Path(__file__).parent/"static"/f"icon-{n}.png").write_bytes(icon(n))
