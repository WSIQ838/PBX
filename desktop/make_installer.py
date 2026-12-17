"""Build NSIS include manifests from a bounded, reviewed staging tree, without extra npm packagers."""
from pathlib import Path
import json
import re
import struct

REQUIRED={"PBX Desktop.exe","LICENSE","LICENSES.chromium.html","resources/app/main.cjs",
          "resources/app/policy.cjs","resources/app/preload.cjs","resources/app/launcher.html",
          "resources/app/launcher.js","resources/app/launcher.css","resources/app/package.json"}
RESERVED={"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}

def validate_component(part):
    if (not re.fullmatch(r"[A-Za-z0-9_.+ -]{1,100}",part) or part[-1] in ". "
        or part.split(".")[0].upper() in RESERVED):
        raise ValueError("Unsafe Windows filename in stage")

def verify_x64(path):
    with path.open("rb") as f:
        data=f.read(64)
        if len(data)!=64 or data[:2]!=b"MZ":raise ValueError("Missing Windows PE header")
        offset=struct.unpack_from("<I",data,60)[0]
        if not 64<=offset<=1024*1024:raise ValueError("Invalid Windows PE header offset")
        f.seek(offset)
        if f.read(6)!=b"PE\x00\x00\x64\x86":raise ValueError("Expected Windows x64 runtime")

def manifests(stage):
    if not stage.is_dir() or stage.is_symlink():raise ValueError("Missing staging directory")
    files=[];dirs=set();seen=set();total=0
    for path in stage.rglob("*"):
        rel=path.relative_to(stage)
        for part in rel.parts:validate_component(part)
        normalized=rel.as_posix().casefold()
        if normalized in seen or path.is_symlink():raise ValueError("Ambiguous stage path or symlink")
        seen.add(normalized)
        if path.is_dir():continue
        if not path.is_file():raise ValueError("Non-regular stage file")
        total+=path.stat().st_size
        if total>500*1024*1024 or len(files)>=500:raise ValueError("Stage exceeds package budget")
        files.append(rel)
        dirs.update(parent for parent in rel.parents if parent!=Path("."))
    if not REQUIRED<={p.as_posix() for p in files}:raise ValueError("Missing required payload files")
    if any(p.as_posix().casefold() in {"resources/default_app.asar","uninstall.exe"} for p in files):
        raise ValueError("Unexpected default application or uninstaller in payload")
    verify_x64(stage/"PBX Desktop.exe")
    install=[];uninstall=[]
    def target(path):
        return "$INSTDIR" if path==Path(".") else "$INSTDIR\\"+"\\".join(path.parts)
    for rel in sorted(files,key=lambda p:p.as_posix()):
        install.extend([f'SetOutPath "{target(rel.parent)}"', "IfErrors install_failed",
                        f'File "stage/{rel.as_posix()}"', "IfErrors install_failed"])
        uninstall.extend([f'Delete "{target(rel)}"', f'IfFileExists "{target(rel)}" uninstall_failed'])
    for rel in sorted(dirs,key=lambda p:(-len(p.parts),p.as_posix())):
        uninstall.append(f'RMDir "{target(rel)}"')
    return "\n".join(install)+"\n", "\n".join(uninstall)+"\n"


def main():
    root=Path(__file__).resolve().parent
    version=json.loads((root/"package.json").read_text())["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version):raise ValueError("Unsupported installer version")
    install,uninstall=manifests(root/"stage")
    build=root/"build";build.mkdir(exist_ok=True)
    (root/"dist").mkdir(exist_ok=True)
    (build/"version.nsh").write_text(f'!define PRODUCT_VERSION "{version}"\n',encoding="utf-8")
    (build/"install-files.nsh").write_text(install,encoding="utf-8")
    (build/"uninstall-files.nsh").write_text(uninstall,encoding="utf-8")
    print("Generated bounded install/uninstall file manifest; run makensis installer.nsi.")

if __name__=="__main__":
    main()
