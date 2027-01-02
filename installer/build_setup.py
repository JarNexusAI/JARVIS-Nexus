"""Build approved ZIP into public installer only. No launch, upload, install or cleanup."""
from pathlib import Path
import argparse, hashlib, json, os, re, stat, struct, subprocess, zipfile

STAGE=Path(__file__).resolve().parent
VERSION="0.1.14.11"
LAUNCHER="JARVIS_0.1.14.11.exe"
SETUP="JARVIS-Nexus-Setup-0.1.14.11.exe"
CSC=Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
MAX_ARCHIVE=2113929216
MAX_UNPACKED=3221225472
MAX_ENTRY=512*1024*1024
MAX_FILES=24000
DEVICE=re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)",re.I)
HASH=re.compile(r"^[0-9a-f]{64}$")

def sha(path):
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(4*1024*1024),b""):digest.update(chunk)
    return digest.hexdigest()

def ordinary(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0):
        raise ValueError("nonordinary input")
    return path

def safe(name):
    if not isinstance(name,str) or not name or len(name)>520 or name.startswith("/") or name.endswith("/") or "\\" in name:return False
    parts=name.split("/")
    if len(parts)>24:return False
    return all(p and len(p)<=180 and p not in (".","..") and not p.endswith(("."," ")) and not DEVICE.match(p)
               and not any(ord(ch)<32 or 127<=ord(ch)<=159 or ch in '\\:*?"<>|' for ch in p) for p in parts)

def inspect(archive, expected, launcher_expected):
    ordinary(archive)
    if not HASH.fullmatch(expected) or not HASH.fullmatch(launcher_expected) or not 0<archive.stat().st_size<=MAX_ARCHIVE or sha(archive)!=expected:
        raise ValueError("approved portable ZIP SHA/size mismatch")
    rows={};folded=set();folders=set();total=0
    with zipfile.ZipFile(archive) as z:
        if not 1<=len(z.infolist())<=MAX_FILES:raise ValueError("invalid archive entry count")
        for member in z.infolist():
            name=member.filename;key=name.casefold()
            if (not safe(name) or key in folded or member.is_dir() or member.flag_bits&1
                    or member.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)
                    or stat.S_ISLNK(member.external_attr>>16) or key==".jarvis-public-install-v1"
                    or not 0<=member.file_size<=MAX_ENTRY):raise ValueError("unsafe member: "+name)
            # Public package must never carry local model weights or private state.
            if (name.lower().endswith((".gguf",".tzf",".sqlite",".sqlite3",".db",".log",".tmp",".bak"))
                or name.startswith(("TinyASR/","qt-runtime-6.8.3/","qa/","voice/","new/"))
                or "AI-TRAINING-DATASET" in name):raise ValueError("prohibited public member: "+name)
            folded.add(key);parts=name.split("/")
            for i in range(1,len(parts)):folders.add("/".join(parts[:i]).casefold())
            digest=hashlib.sha256();count=0
            with z.open(member) as stream:
                for chunk in iter(lambda:stream.read(4*1024*1024),b""):
                    count+=len(chunk)
                    if count>member.file_size:raise ValueError("member exceeds declared size")
                    digest.update(chunk)
            if count!=member.file_size:raise ValueError("member truncated")
            rows[name]=(count,digest.hexdigest());total+=count
            if total>MAX_UNPACKED:raise ValueError("archive uncompressed limit")
        if folded & folders:raise ValueError("file/directory collision")
        if LAUNCHER not in rows or rows[LAUNCHER][1]!=launcher_expected or rows[LAUNCHER][0]<64:raise ValueError("inner launcher SHA mismatch")
        if "SHA256SUMS.txt" not in rows or rows["SHA256SUMS.txt"][0]>8*1024*1024:raise ValueError("missing public inner verification")
        sums={}
        for line in z.read("SHA256SUMS.txt").decode("utf-8-sig").splitlines():
            h,sep,n=line.partition("  ")
            if not sep or not HASH.fullmatch(h) or not safe(n) or n in sums:raise ValueError("invalid public SHA256SUMS")
            sums[n]=h
        if sums!={n:h for n,(size,h) in rows.items() if n!="SHA256SUMS.txt"}:raise ValueError("inner member SHA inventory mismatch")
    if sha(archive)!=expected:raise ValueError("approved archive changed during verification")
    return rows,total

def pe_x64(path):
    with path.open("rb") as f:
        f.seek(0x3c);off=struct.unpack("<I",f.read(4))[0];f.seek(off)
        if f.read(4)!=b"PE\0\0" or struct.unpack("<H",f.read(2))[0]!=0x8664:raise ValueError("expected x64 Setup PE")

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--archive",type=Path,required=True);ap.add_argument("--archive-sha",required=True)
    ap.add_argument("--launcher-sha",required=True);ap.add_argument("--icon",type=Path,required=True);ap.add_argument("--icon-sha",required=True)
    ap.add_argument("--validate-only",action="store_true")
    args=ap.parse_args()
    archive=ordinary(args.archive.resolve());icon=ordinary(args.icon.resolve())
    if not HASH.fullmatch(args.icon_sha) or sha(icon)!=args.icon_sha:raise ValueError("approved icon SHA mismatch")
    rows,total=inspect(archive,args.archive_sha,args.launcher_sha)
    print(json.dumps({"portable_members":len(rows),"unpacked_bytes":total,"archive_sha":args.archive_sha,"launcher_sha":args.launcher_sha}),flush=True)
    if args.validate_only:return
    out=STAGE/"build-0.1.14.11"
    if out.exists():raise ValueError("installer build output already exists; preserve it")
    out.mkdir()
    tsv=out/"public.tsv"
    tsv.write_bytes("".join(f"{size}\t{h}\t{name}\n" for name,(size,h) in sorted(rows.items(),key=lambda kv:kv[0].casefold())).encode("utf8"))
    pins=out/"SetupPins.cs"
    pins.write_text(f"""internal static class SetupPins {{
    internal const string Version="{VERSION}",ArchiveSha="{args.archive_sha}",ManifestSha="{sha(tsv)}",Launcher="{LAUNCHER}";
    internal const long ArchiveBytes={archive.stat().st_size}L,UnpackedBytes={total}L;
    internal const int Entries={len(rows)};
}}
""",encoding="utf8")
    setup=out/SETUP
    refs=["/r:System.IO.Compression.dll","/r:System.IO.Compression.FileSystem.dll","/r:System.Windows.Forms.dll","/r:System.Drawing.dll"]
    subprocess.run([str(CSC),"/nologo","/optimize+","/target:winexe","/platform:x64","/out:"+str(setup),"/win32icon:"+str(icon),
                    "/win32manifest:"+str(STAGE/"Setup.manifest"),"/resource:"+str(archive)+",public.zip","/resource:"+str(tsv)+",public.tsv",*refs,str(STAGE/"Setup.cs"),str(pins)],cwd=out,check=True)
    pe_x64(setup)
    if setup.stat().st_size>=2*1024**3:raise ValueError("Setup EXE exceeds GitHub single-asset limit")
    verifier=out/"VerifySetup.exe"
    subprocess.run([str(CSC),"/nologo","/optimize+","/target:exe","/platform:x64","/out:"+str(verifier),str(STAGE/"VerifySetup.cs")],cwd=out,check=True)
    result=subprocess.run([str(verifier),str(setup),str(archive),str(tsv)],cwd=out,check=True,capture_output=True,text=True)
    (out/"embedded-verifier.log").write_text(result.stdout,encoding="utf8")
    print(result.stdout,flush=True)
    report={"setup":SETUP,"setup_sha256":sha(setup),"setup_bytes":setup.stat().st_size,"archive_sha256":args.archive_sha,"archive_bytes":archive.stat().st_size,"archive_members":len(rows),"unpacked_bytes":total,"launcher_sha256":args.launcher_sha,"manifest_sha256":sha(tsv),"icon_sha256":args.icon_sha,"source_sha256":sha(STAGE/"Setup.cs"),"pins_sha256":sha(pins),"embedded_resources_byte_equal":True,"x64":True,"scope":"compiled and read embedded bytes; Setup/inner launcher not executed"}
    (out/"SETUP_VERIFICATION.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(json.dumps(report),flush=True)

if __name__=="__main__":
    # Avoid competing with other build tasks on the owner's low-power computer.
    import ctypes
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),0x4000)
    main()
