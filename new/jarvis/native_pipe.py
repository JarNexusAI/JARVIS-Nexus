"""Windows-only exact native helper named-pipe relay (isolated stage).

Only the pinned local helper image and same Windows SID may connect. The pipe
carries bounded authenticated-association messages, not browser actions.
A real application's explicit UI and protected credential adapters are required;
this module never installs the browser extension or touches a user's profile.
"""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import hashlib,json,os,pathlib,stat,struct,threading,time
from .native_authority import ORIGIN,EXTENSION,PROTOCOL,VERSION
MAX_FRAME=4096
INVALID=C.c_void_p(-1).value
ERROR_PIPE_CONNECTED=535;ERROR_PIPE_LISTENING=536;ERROR_NO_DATA=232;ERROR_BROKEN_PIPE=109
TOKEN_QUERY=8;PROCESS_QUERY_LIMITED_INFORMATION=0x1000
class PipeUnavailable(Exception):
 def __init__(self):super().__init__('NATIVE_PIPE_UNAVAILABLE')
class SecurityAttributes(C.Structure):
 _fields_=(('nLength',W.DWORD),('lpSecurityDescriptor',C.c_void_p),('bInheritHandle',W.BOOL))
class SIDAttributes(C.Structure):
 _fields_=(('Sid',C.c_void_p),('Attributes',W.DWORD))
class TOKEN_USER(C.Structure):
 _fields_=(('User',SIDAttributes),)
def _api():
 if os.name!='nt':raise PipeUnavailable()
 k=C.WinDLL('kernel32.dll',use_last_error=True,winmode=0x800);a=C.WinDLL('advapi32.dll',use_last_error=True,winmode=0x800)
 def fn(d,n,rest,args):
  f=getattr(d,n);f.restype=rest;f.argtypes=args;return f
 handle=W.HANDLE;pd=C.POINTER(W.DWORD)
 return dict(
  current=fn(k,'GetCurrentProcess',handle,[]),
  open=fn(k,'OpenProcess',handle,[W.DWORD,W.BOOL,W.DWORD]),
  close=fn(k,'CloseHandle',W.BOOL,[handle]),
  free=fn(k,'LocalFree',C.c_void_p,[C.c_void_p]),
  opentoken=fn(a,'OpenProcessToken',W.BOOL,[handle,W.DWORD,C.POINTER(handle)]),
  tokeninfo=fn(a,'GetTokenInformation',W.BOOL,[handle,W.DWORD,C.c_void_p,W.DWORD,pd]),
  sidstr=fn(a,'ConvertSidToStringSidW',W.BOOL,[C.c_void_p,C.POINTER(W.LPWSTR)]),
  sddl=fn(a,'ConvertStringSecurityDescriptorToSecurityDescriptorW',W.BOOL,[W.LPCWSTR,W.DWORD,C.POINTER(C.c_void_p),pd]),
  make=fn(k,'CreateNamedPipeW',handle,[W.LPCWSTR,W.DWORD,W.DWORD,W.DWORD,W.DWORD,W.DWORD,W.DWORD,C.POINTER(SecurityAttributes)]),
  connect=fn(k,'ConnectNamedPipe',W.BOOL,[handle,C.c_void_p]),
  disconnect=fn(k,'DisconnectNamedPipe',W.BOOL,[handle]),
  pid=fn(k,'GetNamedPipeClientProcessId',W.BOOL,[handle,pd]),
  image=fn(k,'QueryFullProcessImageNameW',W.BOOL,[handle,W.DWORD,W.LPWSTR,pd]),
  read=fn(k,'ReadFile',W.BOOL,[handle,C.c_void_p,W.DWORD,pd,C.c_void_p]),
  write=fn(k,'WriteFile',W.BOOL,[handle,C.c_void_p,W.DWORD,pd,C.c_void_p]))
def process_sid(api,proc):
 token=W.HANDLE()
 if not api['opentoken'](proc,TOKEN_QUERY,C.byref(token)):raise PipeUnavailable()
 try:
  length=W.DWORD();api['tokeninfo'](token,1,None,0,C.byref(length))
  if not 1<=length.value<=65536:raise PipeUnavailable()
  buff=C.create_string_buffer(length.value)
  if not api['tokeninfo'](token,1,buff,length,C.byref(length)):raise PipeUnavailable()
  sid=C.cast(buff,C.POINTER(TOKEN_USER)).contents.User.Sid;txt=W.LPWSTR()
  if not api['sidstr'](sid,C.byref(txt)):raise PipeUnavailable()
  try:
   value=txt.value
   if not value or len(value)>184 or not value.startswith('S-1-') or any(c not in 'S-0123456789' for c in value):raise PipeUnavailable()
   return value
  finally:api['free'](C.cast(txt,C.c_void_p))
 finally:api['close'](token)
def current_sid():return process_sid(_api(),_api()['current']())
def pipe_name(sid):return r'\\.\pipe\Jarvis.BrowserNative.v1.'+hashlib.sha256(sid.encode('utf8')).hexdigest()
def _plain(p):
 s=p.lstat()
 return not stat.S_ISLNK(s.st_mode) and not getattr(s,'st_file_attributes',0)&0x400
def pinned(helper,digest):
 p=pathlib.Path(helper)
 try:
  if not p.is_absolute() or not all(_plain(x) for x in (p,*p.parents)):raise PipeUnavailable()
  s=p.lstat()
  if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<2*1024*1024:raise PipeUnavailable()
  with p.open('rb') as f:h=hashlib.sha256(f.read(2*1024*1024)).hexdigest()
  if h!=digest:raise PipeUnavailable()
  return p
 except (OSError,TypeError,ValueError):raise PipeUnavailable() from None
def pairs(items):
 result={}
 for k,v in items:
  if k in result:raise ValueError()
  result[k]=v
 return result
class NativePipeServer:
 def __init__(self,authority,broker_binding,helper,helper_sha256):
  self.authority=authority;self.binding=broker_binding;self.helper=pathlib.Path(helper);self.sha=helper_sha256
  self.api=_api();self.sid=process_sid(self.api,self.api['current']());self.name=pipe_name(self.sid)
  self.stopped=threading.Event();self.ready=threading.Event();self.thread=None;self.failure=False
  self._lock=threading.RLock()
 def start(self):
  with self._lock:
   if self.thread is not None and self.thread.is_alive():return self.ready.is_set() and not self.failure
   pinned(self.helper,self.sha)
   self.stopped.clear();self.ready.clear();self.failure=False
   self.thread=threading.Thread(target=self._run,name='Jarvis-native-pair',daemon=True);self.thread.start()
  self.ready.wait(2.0);return self.ready.is_set() and not self.failure
 def stop(self):
  self.stopped.set()
  # Authority fences any pending GUI confirmation immediately.
  self.authority.disable_now()
  t=self.thread
  if t is not None and t is not threading.current_thread():t.join(1.0)
 def _make(self):
  # Current user and SYSTEM only, protected DACL, explicit current-user owner.
  sd=C.c_void_p();sddl=f'O:{self.sid}D:P(A;;GA;;;SY)(A;;GA;;;{self.sid})'
  if not self.api['sddl'](sddl,1,C.byref(sd),None):raise PipeUnavailable()
  try:
   sa=SecurityAttributes(C.sizeof(SecurityAttributes),sd,False)
   # Byte mode, nonblocking poll, only one local instance, first-instance
   # prevents silently attaching to another server's name.
   h=self.api['make'](self.name,3|0x80000,1|8,1,8192,8192,0,C.byref(sa))
   if not h or h==INVALID:raise PipeUnavailable()
   return h
  finally:self.api['free'](sd)
 def _client(self,h):
  pid=W.DWORD()
  if not self.api['pid'](h,C.byref(pid)) or not pid.value:raise PipeUnavailable()
  p=self.api['open'](PROCESS_QUERY_LIMITED_INFORMATION,False,pid.value)
  if not p:raise PipeUnavailable()
  try:
   if process_sid(self.api,p)!=self.sid:raise PipeUnavailable()
   name=C.create_unicode_buffer(32768);length=W.DWORD(len(name))
   if not self.api['image'](p,0,name,C.byref(length)):raise PipeUnavailable()
   if os.path.normcase(os.path.abspath(name.value))!=os.path.normcase(str(self.helper)):raise PipeUnavailable()
   pinned(self.helper,self.sha)
   again=W.DWORD()
   if not self.api['pid'](h,C.byref(again)) or again.value!=pid.value:raise PipeUnavailable()
  finally:self.api['close'](p)
 def _read_exact(self,h,n,deadline,empty_ok=False):
  out=bytearray()
  while len(out)<n:
   if self.stopped.is_set() or time.monotonic()>deadline:raise PipeUnavailable()
   b=C.create_string_buffer(n-len(out));got=W.DWORD()
   if self.api['read'](h,b,len(b),C.byref(got),None):
    if got.value:out+=b.raw[:got.value];continue
   else:
    err=C.get_last_error()
    if err==ERROR_BROKEN_PIPE:
     if empty_ok and not out:return None
     raise PipeUnavailable()
    if err not in (ERROR_NO_DATA,ERROR_PIPE_LISTENING):raise PipeUnavailable()
   self.stopped.wait(.025)
  return bytes(out)
 def _read(self,h,deadline,empty_ok=False):
  head=self._read_exact(h,4,deadline,empty_ok=empty_ok)
  if head is None:return None
  n=struct.unpack('<I',head)[0]
  if not 0<n<=MAX_FRAME:raise PipeUnavailable()
  try:
   raw=self._read_exact(h,n,deadline)
   r=json.loads(raw.decode('ascii'),object_pairs_hook=pairs)
   if type(r) is not dict or len(r)>12 or not all(type(k) is str and type(v) is str and len(k)<=24 and len(v)<=128 for k,v in r.items()):raise ValueError()
   return r
  except (UnicodeError,ValueError,TypeError):raise PipeUnavailable() from None
 def _write(self,h,body,deadline):
  data=json.dumps(body,ensure_ascii=True,separators=(',',':'),sort_keys=True).encode('ascii')
  if not 0<len(data)<=MAX_FRAME:raise PipeUnavailable()
  data=struct.pack('<I',len(data))+data;off=0
  while off<len(data):
   if self.stopped.is_set() or time.monotonic()>deadline:raise PipeUnavailable()
   b=C.create_string_buffer(data[off:]);got=W.DWORD()
   if self.api['write'](h,b,len(data)-off,C.byref(got),None):
    if got.value:off+=got.value;continue
   elif C.get_last_error() not in (ERROR_NO_DATA,ERROR_PIPE_LISTENING):raise PipeUnavailable()
   self.stopped.wait(.025)
 def _serve(self,h):
  self._client(h);deadline=time.monotonic()+120.
  hello=self._read(h,min(deadline,time.monotonic()+2.0))
  if hello!={'op':'hello','extension':EXTENSION,'version':VERSION,'protocol':PROTOCOL}:raise PipeUnavailable()
  channel=self.authority.channel(self.binding,ORIGIN)
  self._write(h,{'status':'ready'},time.monotonic()+2)
  for _ in range(6):
   raw=self._read(h,min(deadline,time.monotonic()+45),empty_ok=True)
   if raw is None:return
   response=self.authority.handle(channel,raw)
   self._write(h,response,min(deadline,time.monotonic()+2))
   if response.get('status') in ('bound','revoked','error'):
    # The relay must have consumed the last response before server disconnect;
    # otherwise Windows may discard unread data. ACK is transport only.
    try:
     if self._read(h,min(deadline,time.monotonic()+2))!={'op':'ack'}:raise PipeUnavailable()
    except PipeUnavailable:pass
    return
 def _run(self):
  h=None
  try:
   h=self._make();self.ready.set()
   while not self.stopped.is_set():
    ok=self.api['connect'](h,None)
    if ok or C.get_last_error()==ERROR_PIPE_CONNECTED:
     try:self._serve(h)
     except Exception:pass  # No sensitive payload, raw error, or credentials logged.
     finally:self.api['disconnect'](h)
    elif C.get_last_error() in (ERROR_PIPE_LISTENING,ERROR_NO_DATA):
     if C.get_last_error()==ERROR_NO_DATA:self.api['disconnect'](h)
     self.stopped.wait(.1)
    else:raise PipeUnavailable()
  except Exception:self.failure=True
  finally:
   if h and h!=INVALID:self.api['close'](h)
   self.ready.set()

