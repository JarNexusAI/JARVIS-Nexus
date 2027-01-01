"""Read-only pinned Qt runtime identity and constrained package import support.

No package installation, network, copying or manifest writes. The manifest
describes installed RECORD contents; it is not a publisher signature.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import importlib.abc
import importlib.machinery
import json
import re
import stat
import sys
from email.parser import Parser
from pathlib import Path

VERSION="6.8.3"
WHEEL_TAG="cp39-abi3-win_amd64"
DIST_INFO={
    "PySide6": "PySide6_Essentials-6.8.3.dist-info",
    "shiboken6": "shiboken6-6.8.3.dist-info",
}
DIST_NAMES={"PySide6":"pyside6-essentials","shiboken6":"shiboken6"}
CRITICAL=frozenset({
    "PySide6/__init__.py", "PySide6/QtCore.pyd", "PySide6/QtGui.pyd",
    "PySide6/QtWidgets.pyd", "PySide6/QtQuick.pyd", "PySide6/QtOpenGLWidgets.pyd",
    "PySide6/Qt6Core.dll", "PySide6/Qt6Gui.dll", "PySide6/Qt6Widgets.dll",
    "PySide6/Qt6Quick.dll", "PySide6/Qt6Qml.dll", "PySide6/Qt6OpenGLWidgets.dll",
    "PySide6/pyside6.abi3.dll", "PySide6/pyside6qml.abi3.dll",
    "PySide6/plugins/platforms/qwindows.dll", "shiboken6/__init__.py",
    "shiboken6/Shiboken.pyd", "shiboken6/shiboken6.abi3.dll",
})
MAX_METADATA=4_000_000
MAX_FILES=12_000
MAX_BYTES=1_000_000_000
_HASH=re.compile(r"sha256=([A-Za-z0-9_-]{43})\Z")
_SCRIPT=re.compile(r"\.\./\.\./Scripts/pyside6-[a-z0-9-]+\.exe\Z",re.I)
_DEVICE=re.compile(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?\Z",re.I)
_BAD_PATH=re.compile(r'[\x00-\x1f\\:<>"|?*]')
_SIZE=re.compile(r"(0|[1-9][0-9]*)\Z")

class RuntimeIdentityError(ValueError):
    pass

def _link(path):
    # One lstat rather than separate is_symlink + is_junction queries.
    # Same Windows junction/symlink rejection, no path resolution/following.
    try:
        info=path.lstat()
    except (FileNotFoundError,NotADirectoryError):
        return False
    return (stat.S_ISLNK(info.st_mode) or
            getattr(info,"st_reparse_tag",0)==getattr(stat,"IO_REPARSE_TAG_MOUNT_POINT",-1))

def _site(site):
    candidate=Path(site)
    if not candidate.is_absolute() or not candidate.is_dir() or _link(candidate):
        raise RuntimeIdentityError("Qt runtime site must be an existing absolute non-redirected directory")
    return candidate.resolve(strict=True)

def _relative(value):
    # RECORD paths are canonical POSIX names. Checking separators and every
    # component directly is equivalent to constructing PurePosixPath only
    # to re-serialize it, and cheaper for thousands of manifest rows.
    if type(value) is not str or not value or _BAD_PATH.search(value):
        raise RuntimeIdentityError("Unsafe Qt RECORD path")
    parts=tuple(value.split("/"))
    if any(x in ("",".","..") or x.endswith((" ",".")) or _DEVICE.fullmatch(x) for x in parts):
        raise RuntimeIdentityError("Unsafe Qt RECORD path")
    return parts


def _file(site,relative,required=True):
    p=_relative(relative)
    current=site
    for part in p:
        current=current/part
        if _link(current):
            raise RuntimeIdentityError("Redirected Qt runtime entry")
    if required and not current.is_file():
        raise RuntimeIdentityError("Missing Qt runtime entry")
    return current

def _read(site,relative):
    with _file(site,relative).open("rb") as stream:
        result=stream.read(MAX_METADATA+1)
    if len(result)>MAX_METADATA:
        raise RuntimeIdentityError("Oversized Qt metadata")
    return result

def _digest(data):
    return hashlib.sha256(data).hexdigest()

def _digest_file(path):
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1<<20),b""):
            digest.update(block)
    return digest.hexdigest()

def _name(value):
    return re.sub(r"[-_.]+","-",str(value)).lower()

def _metadata(site,package,dist):
    prefix=dist+"/"
    raw_meta=_read(site,prefix+"METADATA")
    raw_wheel=_read(site,prefix+"WHEEL")
    raw_record=_read(site,prefix+"RECORD")
    meta=Parser().parsestr(raw_meta.decode("utf8"))
    wheel=Parser().parsestr(raw_wheel.decode("utf8"))
    if (_name(meta.get("Name"))!=DIST_NAMES[package] or meta.get_all("Version")!=[VERSION]
            or wheel.get_all("Tag")!=[WHEEL_TAG] or wheel.get("Root-Is-Purelib")!="false"):
        raise RuntimeIdentityError("Unexpected Qt distribution identity or ABI")
    if package=="PySide6":
        required=meta.get_all("Requires-Dist") or []
        if len(required)!=1 or re.sub(r"\s+","",required[0]).lower()!="shiboken6=="+VERSION:
            raise RuntimeIdentityError("Unexpected Qt shiboken requirement")
    entries={}
    seen=set()
    record_self=False
    for row in csv.reader(io.StringIO(raw_record.decode("utf8"),newline=""),strict=True):
        if len(row)!=3:
            raise RuntimeIdentityError("Malformed Qt RECORD")
        relative,encoded,size=row
        # Wheel installer-generated CLI wrappers are outside site-packages and
        # unnecessary for runtime. Never resolve/traverse their relative paths.
        if package=="PySide6" and _SCRIPT.fullmatch(relative):
            continue
        p=_relative(relative)
        if p[0] not in (package,dist):
            raise RuntimeIdentityError("Qt RECORD entry outside owned roots")
        key=relative.casefold()
        if key in seen:
            raise RuntimeIdentityError("Duplicate Qt RECORD path")
        seen.add(key)
        if not encoded:
            if size or not (relative==prefix+"RECORD" or
                    ("__pycache__" in p and relative.endswith(".pyc"))):
                raise RuntimeIdentityError("Unhashed Qt runtime entry")
            if relative==prefix+"RECORD":
                record_self=True
            continue
        matched=_HASH.fullmatch(encoded)
        if not matched or not _SIZE.fullmatch(size):
            raise RuntimeIdentityError("Unsupported Qt RECORD integrity entry")
        raw_hash=base64.urlsafe_b64decode(matched.group(1)+"=")
        if len(raw_hash)!=32 or base64.urlsafe_b64encode(raw_hash).decode("ascii").rstrip("=")!=matched.group(1):
            raise RuntimeIdentityError("Invalid Qt RECORD hash")
        length=int(size)
        if length>MAX_BYTES:
            raise RuntimeIdentityError("Oversized Qt entry")
        entries[relative]={"bytes":length,"sha256":raw_hash.hex()}
    for name,data in (("METADATA",raw_meta),("WHEEL",raw_wheel)):
        entry=entries.get(prefix+name)
        if entry!={"bytes":len(data),"sha256":_digest(data)}:
            raise RuntimeIdentityError("Qt metadata differs from RECORD")
    if not record_self:
        raise RuntimeIdentityError("Missing RECORD self entry")
    entries[prefix+"RECORD"]={"bytes":len(raw_record),"sha256":_digest(raw_record)}
    return entries

def describe_runtime(site):
    """Pure metadata description, deterministic across equal RECORD content.

    Does not import Qt or hash native code. Use verify_runtime(..., level='full')
    against a trusted manifest during an explicitly authorized setup/audit.
    """
    root=_site(site)
    entries={}
    for package,dist in DIST_INFO.items():
        part=_metadata(root,package,dist)
        if entries.keys() & part.keys():
            raise RuntimeIdentityError("Qt distributions overlap")
        entries.update(part)
    if not CRITICAL.issubset(entries):
        raise RuntimeIdentityError("Required Qt runtime files missing from RECORD")
    if len(entries)>MAX_FILES or sum(e["bytes"] for e in entries.values())>MAX_BYTES:
        raise RuntimeIdentityError("Qt runtime manifest exceeds safety limits")
    return {"schema":1,"qt_version":VERSION,"python":"3.12-x64",
            "wheel_tag":WHEEL_TAG,"files":dict(sorted(entries.items()))}

def canonical_manifest(manifest):
    return json.dumps(manifest,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False)

def read_manifest(path):
    raw=Path(path)
    if _link(raw) or not raw.is_file():
        raise RuntimeIdentityError("Manifest must be an ordinary file")
    with raw.open("rb") as stream:
        data=stream.read(MAX_METADATA+1)
    if len(data)>MAX_METADATA:
        raise RuntimeIdentityError("Oversized Qt manifest")
    def pairs(values):
        out={}
        for key,value in values:
            if key in out:
                raise RuntimeIdentityError("Duplicate manifest key")
            out[key]=value
        return out
    return json.loads(data.decode("utf8"),object_pairs_hook=pairs)

def _strict_tree(root,files):
    import os
    for owned in (*DIST_INFO.keys(),*DIST_INFO.values()):
        directory=root/owned
        if not directory.is_dir() or _link(directory):
            raise RuntimeIdentityError("Missing or redirected Qt owned root")
        for folder,dirs,names in os.walk(directory,followlinks=False):
            for name in dirs:
                if _link(Path(folder)/name):
                    raise RuntimeIdentityError("Redirected Qt runtime directory")
            for name in names:
                path=Path(folder)/name
                relative=path.relative_to(root).as_posix()
                if _link(path) or relative not in files:
                    raise RuntimeIdentityError("Unrecorded file in strict Qt sidecar")


def verify_runtime(site, expected=None, *, level="critical", strict_tree=False):
    """Read-only identity check. 'metadata' checks pinned metadata only;
    'critical' hashes native essentials; 'full' hashes every recorded file.

    Expected must be the trusted descriptor, not arbitrary user data. A
    manifest stored alongside modified files is not a signature or sandbox.
    strict_tree rejects all extras (including bytecode caches), suitable for
    an application-owned sidecar staged only from recorded files, not a live
    pip environment which can contain generated caches.
    """
    if level not in ("metadata","critical","full"):
        raise ValueError("Unknown validation level")
    root=_site(site)
    current=describe_runtime(root)
    if expected is not None and canonical_manifest(expected)!=canonical_manifest(current):
        raise RuntimeIdentityError("Qt manifest identity mismatch")
    selected=() if level=="metadata" else (CRITICAL if level=="critical" else current["files"])
    if strict_tree:
        _strict_tree(root,current["files"])
    for relative in sorted(selected):
        entry=current["files"][relative]
        path=_file(root,relative)
        if path.stat().st_size!=entry["bytes"] or _digest_file(path)!=entry["sha256"]:
            raise RuntimeIdentityError("Qt runtime file integrity mismatch")
    return current

class QtPackageFinder(importlib.abc.MetaPathFinder):
    """Resolve only top-level PySide6/shiboken6 from the exact selected site.

    Do not prepend entire site-packages: a renderer developer venv may also
    contain numpy/pip, which must not shadow JARVIS's base environment.
    """
    def __init__(self,site):
        self.site=_site(site)

    def _origin_ok(self,package,origin):
        if not isinstance(origin,str):
            return False
        try:
            expected=_file(self.site,package+"/__init__.py")
            return Path(origin).resolve(strict=True)==expected.resolve(strict=True)
        except (OSError, RuntimeIdentityError):
            return False

    def find_spec(self,fullname,path=None,target=None):
        if fullname not in DIST_INFO:
            return None
        spec=importlib.machinery.PathFinder.find_spec(fullname,[str(self.site)])
        if spec is None or not self._origin_ok(fullname,spec.origin):
            # Do not silently fall back to another base package if the explicit
            # site vanished or has the wrong top-level package layout.
            raise ModuleNotFoundError("Selected Qt package unavailable",name=fullname)
        return spec

def bind_qt_packages(site):
    """Call before any Qt import, after explicit runtime identity validation."""
    finder=QtPackageFinder(site)
    for package in DIST_INFO:
        loaded=sys.modules.get(package)
        if loaded is not None and not finder._origin_ok(package,getattr(loaded,"__file__",None)):
            raise RuntimeIdentityError("A different Qt runtime was already imported")
    for current in sys.meta_path:
        if isinstance(current,QtPackageFinder):
            if current.site!=finder.site:
                raise RuntimeIdentityError("A different Qt site was already selected")
            return current
    sys.meta_path.insert(0,finder)
    return finder

def probe_runtime(site,expected=None):
    """Optional explicit native probe for launcher integration; never invoked
    by metadata/manifest operations. Requires Python 3.12 x64 on Windows.
    """
    import os
    import struct
    if os.name!="nt" or sys.version_info[:2]!=(3,12) or struct.calcsize("P")!=8:
        raise RuntimeIdentityError("Qt renderer requires Python 3.12 x64 on Windows")
    root=_site(site)
    verify_runtime(root,expected,level="critical" if expected is not None else "metadata")
    bind_qt_packages(root)
    import PySide6,shiboken6
    from PySide6 import QtCore,QtGui,QtWidgets,QtQuick,QtOpenGLWidgets
    for package,module in (("PySide6",PySide6),("shiboken6",shiboken6)):
        if (getattr(module,"__version__",None)!=VERSION or
                Path(module.__file__).resolve().parent.parent!=root):
            raise RuntimeIdentityError("Loaded Qt runtime identity mismatch")
    for module in (QtCore,QtGui,QtWidgets,QtQuick,QtOpenGLWidgets):
        if Path(module.__file__).resolve().parent!=root/"PySide6":
            raise RuntimeIdentityError("Loaded Qt module origin mismatch")
    plugin=Path(QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.PluginsPath)).resolve()
    if plugin!=(root/"PySide6/plugins").resolve() or not (plugin/"platforms/qwindows.dll").is_file():
        raise RuntimeIdentityError("Qt Windows plugin origin mismatch")
    return True


def select_ui_backend(requested, *, prepare_qt, load_qt):
    """Only Qt NEXUS; reject explicitly unsupported UI modes, no fallback."""
    if requested not in ("", "auto", "qt"):
        raise ValueError("Only Qt NEXUS interface is supported")
    prepare_qt()
    return load_qt("qt"),"qt"


def main(argv=None):
    # This CLI only emits a metadata descriptor or validates explicitly
    # supplied local paths. It never writes files, copies, installs or downloads.
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("operation",choices=("describe","verify","probe"))
    parser.add_argument("--site",required=True)
    parser.add_argument("--manifest")
    parser.add_argument("--level",choices=("metadata","critical","full"),default="critical")
    parser.add_argument("--strict-tree",action="store_true")
    args=parser.parse_args(argv)
    try:
        expected=read_manifest(args.manifest) if args.manifest else None
        if args.operation=="describe":
            print(canonical_manifest(describe_runtime(args.site)))
        elif args.operation=="verify":
            verify_runtime(args.site,expected,level=args.level,strict_tree=args.strict_tree)
            print("Qt runtime identity verified:",args.level)
        else:
            probe_runtime(args.site,expected)
            print("Qt import probe passed")
    except Exception as exc:
        print("Qt runtime validation failed:",type(exc).__name__,file=sys.stderr)
        return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
