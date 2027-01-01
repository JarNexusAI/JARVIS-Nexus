"""Internal adapter to pinned Windows Credential Manager helper.
No environment/user strings or key on the command line. No shell, log, or
credential enumeration. Helper path is selected by application packaging only.
"""
from pathlib import Path
import hashlib,json,os,stat,struct,subprocess
from .native_authority import Association,EXTENSION,HEX,PROFILE,match
HELPER_SHA256='236061b2f9ebd2d672068012b9c3d19924609f9205ee9b083f23271a0998e927'
MAX_FRAME=4096
class StoreUnavailable(Exception):
 def __init__(self):super().__init__('TRUST_UNAVAILABLE')
def pairs(items):
 out={}
 for k,v in items:
  if k in out:raise ValueError('duplicate')
  out[k]=v
 return out
def encode(value):
 data=json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('ascii')
 if not 0<len(data)<=MAX_FRAME:raise StoreUnavailable()
 return struct.pack('<I',len(data))+data
def decode(data):
 if type(data) is not bytes or len(data)<5 or len(data)>MAX_FRAME+4 or struct.unpack('<I',data[:4])[0]!=len(data)-4:raise StoreUnavailable()
 try:
  r=json.loads(data[4:].decode('ascii'),object_pairs_hook=pairs)
  if type(r) is not dict or not all(type(k) is str and type(v) is str for k,v in r.items()):raise ValueError()
 except (ValueError,TypeError,UnicodeError):raise StoreUnavailable() from None
 return r
def plain(s):return not stat.S_ISLNK(s.st_mode) and not getattr(s,'st_file_attributes',0)&0x400
def pinned(path):
 path=Path(path)
 if not path.is_absolute():raise StoreUnavailable()
 try:
  for v in [path,*path.parents]:
   if not plain(v.lstat()):raise StoreUnavailable()
  st=path.lstat()
  if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<2*1024*1024:raise StoreUnavailable()
  with path.open('rb') as f:
   digest=hashlib.sha256(f.read(2*1024*1024)).hexdigest()
  if digest!=HELPER_SHA256:raise StoreUnavailable()
 except (OSError,ValueError,TypeError):raise StoreUnavailable() from None
 return path
class CredentialStore:
 def __init__(self,helper,*,steam=False):
  if type(steam) is not bool:raise StoreUnavailable()
  self.helper=Path(helper);self.steam=steam
 def _exchange(self,message):
  if os.name!='nt':raise StoreUnavailable()
  p=pinned(self.helper)
  args=[str(p),'--stdio-v1']
  if self.steam:args.append('--steam')
  try:
   run=subprocess.run(args,input=encode(message),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
     timeout=6,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
   if run.returncode!=0:raise StoreUnavailable()
   return decode(run.stdout)
  except (OSError,ValueError,subprocess.SubprocessError,TypeError):raise StoreUnavailable() from None
 def _snapshot(self):
  r=self._exchange({'op':'snapshot'})
  if r=={'status':'ok','state':'absent'}:return None,None
  if r.get('status')!='ok' or not match(HEX,r.get('epoch')):raise StoreUnavailable()
  if set(r)=={'status','state','epoch'} and r['state']=='tombstone':return r['epoch'],None
  if set(r)!={'status','state','epoch','profile','extension','key'} or r['state']!='active' or not match(PROFILE,r['profile']) or r['extension']!=EXTENSION or not match(HEX,r['key']):raise StoreUnavailable()
  a=Association(r['profile'],r['extension'],r['epoch'],bytes.fromhex(r['key']))
  if not a.valid():raise StoreUnavailable()
  return r['epoch'],a
 def read(self):return self._snapshot()[1]
 def epoch(self):return self._snapshot()[0]
 def install(self,next,expected,explicit):
  if explicit is not True or type(next) is not Association or not next.valid() or expected is not None and not match(HEX,expected):return False
  r=self._exchange({'op':'install','profile':next.profile,'extension':next.extension,'epoch':next.epoch,'key':next.key.hex(),'expected':expected or 'none','approved':'yes'})
  if r=={'status':'conflict'}:return False
  if r!={'status':'ok'}:raise StoreUnavailable()
  return True
 def revoke(self,expected,explicit):
  if explicit is not True or not match(HEX,expected):return False
  r=self._exchange({'op':'revoke','expected':expected,'approved':'yes'})
  if r=={'status':'conflict'}:return False
  if r!={'status':'ok'}:raise StoreUnavailable()
  return True

