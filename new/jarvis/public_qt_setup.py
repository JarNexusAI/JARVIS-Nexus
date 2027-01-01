"""Explicit local Qt6.8.3 first-run downloader, no global installer or live profile.
Invoke only from verified launcher after user consents to first-run preparation.
Never replaces an existing sidecar or imports the downloaded binary before full RECORD verification.
"""
from __future__ import annotations
import argparse, hashlib, importlib.util, json, os, re, shutil, stat, sys, tempfile, urllib.request, zipfile
from pathlib import Path

PINS=(
('PySide6_Essentials-6.8.3-cp39-abi3-win_amd64.whl','https://files.pythonhosted.org/packages/8e/0f/5d8c6da7586e57ee032643e0c0e62335ef1a1add1a980160ddd1654f1d8d/PySide6_Essentials-6.8.3-cp39-abi3-win_amd64.whl',72191029,'3c0fae5550aff69f2166f46476c36e0ef56ce73d84829eac4559770b0c034b07',('PySide6','PySide6_Essentials-6.8.3.dist-info')),
('shiboken6-6.8.3-cp39-abi3-win_amd64.whl','https://files.pythonhosted.org/packages/aa/29/e77f3fba5337f2d98f977eece0fd24cda6cf7d83be2699514d2ca1d34f6c/shiboken6-6.8.3-cp39-abi3-win_amd64.whl',1150998,'bca3a94513ce9242f7d4bbdca902072a1631888e0aa3a8711a52cc5dbe93588f',('shiboken6','shiboken6-6.8.3.dist-info')),
)
FOLDER='qt-runtime-6.8.3'
MAX_FILES=12000; MAX_UNPACKED=1_000_000_000
DEVICE=re.compile(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?\Z',re.I)
BAD=re.compile(r'[\x00-\x1f\\:<>"|?*]')
class PrepareError(RuntimeError): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise PrepareError('unexpected_redirect')

def ordinary(path,directory=False):
    st=path.lstat();k=stat.S_ISDIR if directory else stat.S_ISREG
    if not k(st.st_mode) or getattr(st,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:raise PrepareError('unsafe_path')
    return st

def anchor(root):
    root=Path(root)
    if not root.is_absolute():raise PrepareError('absolute_root_required')
    for parent in (root,*root.parents):ordinary(parent,True)
    return root.resolve(strict=True)

def present(path):
    try:path.lstat();return True
    except FileNotFoundError:return False

def rel(name,roots):
    if not isinstance(name,str) or not name or len(name)>900 or BAD.search(name):raise PrepareError('unsafe_wheel_path')
    parts=name.split('/')
    if len(parts)>30 or parts[0] not in roots or any(not p or p in ('.','..') or p.endswith((' ','.')) or DEVICE.fullmatch(p) for p in parts):raise PrepareError('unsafe_wheel_path')
    return parts

def emit(phase,done=0,total=0):
    print(json.dumps({'phase':phase,'done':done,'total':total},separators=(',',':')),flush=True)

def download(pin,path,progress=emit):
    name,url,length,digest,roots=pin
    req=urllib.request.Request(url,headers={'Accept-Encoding':'identity','User-Agent':'JARVIS-Nexus-Qt-setup/1'})
    opener=urllib.request.build_opener(NoRedirect());h=hashlib.sha256();done=0;last=0
    with opener.open(req,timeout=30) as response,path.open('xb') as out:
        if response.geturl()!=url or response.status!=200:raise PrepareError('unexpected_download_response')
        if response.headers.get('Content-Length') not in (None,str(length)):raise PrepareError('download_length')
        while True:
            block=response.read(1<<20)
            if not block:break
            done+=len(block)
            if done>length:raise PrepareError('download_length')
            h.update(block);out.write(block)
            if done-last>=1<<20:progress('qt_download',done,length);last=done
        out.flush();os.fsync(out.fileno())
    if done!=length or h.hexdigest()!=digest:raise PrepareError('download_integrity')
    progress('qt_download',done,length)

def verify_file(pin,path):
    _,_,length,digest,_=pin
    if ordinary(path).st_size!=length:raise PrepareError('wheel_length')
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):h.update(block)
    if h.hexdigest()!=digest:raise PrepareError('wheel_integrity')

def extract(pin,path,site,seen,aggregate,progress=emit):
    # Validate compressed bytes again before trusting central directory.
    verify_file(pin,path);roots=pin[4]
    with zipfile.ZipFile(path) as z:
        infos=z.infolist();total=0;local=set()
        if not infos or len(infos)>MAX_FILES:raise PrepareError('wheel_member_count')
        for i in infos:
            name=i.filename[:-1] if i.is_dir() else i.filename
            parts=rel(name,roots);key=name.casefold();mode=(i.external_attr>>16)&0xffff
            if i.flag_bits&1 or stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0,stat.S_IFREG,stat.S_IFDIR)) or key in local or key in seen:raise PrepareError('unsafe_wheel_member')
            if i.is_dir() and i.file_size:raise PrepareError('invalid_directory_member')
            local.add(key);total+=i.file_size
            if total+aggregate[0]>MAX_UNPACKED or len(local)+len(seen)>MAX_FILES:raise PrepareError('wheel_limits')
        done=0
        for i in infos:
            name=i.filename[:-1] if i.is_dir() else i.filename;parts=rel(name,roots);target=site.joinpath(*parts)
            if not target.resolve().is_relative_to(site):raise PrepareError('unsafe_wheel_path')
            if os.name=='nt' and len(str(target))>=248:raise PrepareError('install_path_too_long')
            if i.is_dir():target.mkdir(parents=True,exist_ok=True);continue
            target.parent.mkdir(parents=True,exist_ok=True)
            written=0
            with z.open(i) as inp,target.open('xb') as out:
                for block in iter(lambda:inp.read(1<<20),b''):
                    written+=len(block)
                    if written>i.file_size:raise PrepareError('wheel_member_length')
                    out.write(block)
            if written!=i.file_size:raise PrepareError('wheel_member_length')
            done+=written
        seen.update(local);aggregate[0]+=total
    progress('qt_extract',done,total)

def runtime_module():
    path=Path(__file__).resolve().with_name('qt_runtime.py');ordinary(path)
    spec=importlib.util.spec_from_file_location('_jarvis_qt_verify',path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

NOTICE='''Qt for Python / Shiboken 6.8.3, Qt 6.8.3. Obtained directly from the Qt project on PyPI for local installation; no commercial Qt license is asserted. PySide6 and Shiboken upstream metadata permits LGPLv3 or GPLv2/v3; some included Qt tools/components use other licenses. See https://doc.qt.io/qt-6.8/licensing.html and https://doc.qt.io/qtforpython-6.8/licenses.html. License texts: https://www.gnu.org/licenses/lgpl-3.0.txt and https://www.gnu.org/licenses/gpl-3.0.txt . Exact corresponding Qt sources: https://download.qt.io/archive/qt/6.8/6.8.3/single/ ; PySide/Shiboken sources: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/ . Build instructions: https://doc.qt.io/qtforpython-6.8/building_from_source/index.html . All original wheel files and package notices retained. This is not a license for JARVIS first-party code. The sidecar is external, not embedded in JARVIS. A user may independently prepare a compatible replacement and regenerate its own RECORD and manifest using the documented verifier; never disable the integrity check.''' 

def prepare(root,allow_download=False,progress=emit,fetch=download):
    root=anchor(root);dest=root/FOLDER;verify=runtime_module()
    if os.name=='nt' and len(str(dest/'site-packages'))+119>=248:raise PrepareError('install_path_too_long')
    if present(dest):
        ordinary(dest,True);ordinary(dest/'site-packages',True);ordinary(dest/'manifest.json')
        frozen=verify.read_manifest(dest/'manifest.json');verify.verify_runtime(dest/'site-packages',frozen,level='full',strict_tree=True)
        progress('qt_ready');return dest
    if allow_download is not True:raise PrepareError('download_not_approved')
    if shutil.disk_usage(root).free<512*2**20:raise PrepareError('disk_space')
    # Unique temporary root, no overwrite or repair of existing destination.
    with tempfile.TemporaryDirectory(prefix='.q-',dir=root) as work:
        temp=Path(work);stage=temp/'s';site=stage/'site-packages';site.mkdir(parents=True);seen=set();aggregate=[0]
        for pin in PINS:
            wheel=temp/pin[0];fetch(pin,wheel,progress);extract(pin,wheel,site,seen,aggregate,progress)
        expected=verify.describe_runtime(site);verify.verify_runtime(site,expected,level='full',strict_tree=True)
        (stage/'manifest.json').write_text(verify.canonical_manifest(expected)+'\n',encoding='utf8')
        (stage/'QT-LICENSE-NOTICE.txt').write_text(NOTICE+'\n',encoding='utf8')
        (stage/'wheel-provenance.json').write_text(json.dumps({'source':'official PyPI Qt project downloads','wheels':[{'filename':p[0],'url':p[1],'bytes':p[2],'sha256':p[3]} for p in PINS]},indent=2)+'\n',encoding='utf8')
        # Revalidate path before publication; Windows os.rename refuses existing target.
        if anchor(root)!=root or present(dest):raise PrepareError('sidecar_conflict')
        os.rename(stage,dest)
    progress('qt_ready');return dest

def main():
    a=argparse.ArgumentParser();a.add_argument('--root',required=True);a.add_argument('--allow-download',action='store_true');args=a.parse_args()
    try:prepare(Path(args.root),args.allow_download)
    except Exception as exc:
        # Fixed error class/category only; no local paths or transport secrets.
        print(json.dumps({'phase':'qt_error','code':str(exc) if isinstance(exc,PrepareError) else type(exc).__name__}),flush=True);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())