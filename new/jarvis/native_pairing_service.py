"""Local lifecycle for one-time browser Native Messaging association.
Registry installation is an explicit Settings action, never startup.
Only this exact helper/extension host is registered; existing unrelated
registry entries are not replaced. No browser profile files are read.
"""
from __future__ import annotations
import hashlib,json,os,stat,threading
from pathlib import Path
from .native_authority import Authority,Association,EXTENSION,ORIGIN
from .credential_store import CredentialStore
from .native_pipe import NativePipeServer,pinned
NATIVE_KEY='browser_native_association_enabled'
MODE_KEY='browser_extension_mode'
BROWSER_KEY='browser_native_association_browser'
HOST='com.jarvis.browser_association'
# Exact compiled and independently tested 1.0.16 broker.
HOST_SHA='b4a029d2466544a0de972d12be51e2f0d8b172f9d874cbade7d2ca6389c6e87d'
LEGACY_HOST_SHA='37bdaa9a8bfe8c6e54dc87343b253e7e366394819aa03d793c53e9c8a06f7f4f'
ROOT=Path(__file__).resolve().parent/'native_browser_helpers'
REGISTRY={'chrome':r'Software\Google\Chrome\NativeMessagingHosts\\'+HOST,
          'edge':r'Software\Microsoft\Edge\NativeMessagingHosts\\'+HOST,
          'opera_gx':r'Software\Google\Chrome\NativeMessagingHosts\\'+HOST}
class NativeUnavailable(RuntimeError):
 def __init__(self,code='unavailable'):super().__init__(code if code in ('unavailable','registry_conflict','file_conflict','consent','revoke_unconfirmed','not_registered') else 'unavailable')
def plain(p):
 s=p.lstat()
 return not stat.S_ISLNK(s.st_mode) and not getattr(s,'st_file_attributes',0)&0x400
def exact_file(path,data,*,create):
 path=Path(path)
 if path.exists():
  if not plain(path) or not path.is_file() or path.stat().st_size!=len(data) or path.read_bytes()!=data:raise NativeUnavailable('file_conflict')
  return
 if not create:raise NativeUnavailable('not_registered')
 # Never overwrite a foreign file. Copy only bounded pinned contents.
 try:
  with path.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
 except FileExistsError:raise NativeUnavailable('file_conflict') from None
 if not plain(path) or path.stat().st_size!=len(data) or path.read_bytes()!=data:raise NativeUnavailable('file_conflict')
def directory(data,create=False):
 root=Path(data).absolute();d=root/'browser_native'
 if not root.is_dir() or not all(plain(p) for p in (root,*root.parents)):raise NativeUnavailable('file_conflict')
 if d.exists():
  if not plain(d) or not d.is_dir():raise NativeUnavailable('file_conflict')
 elif create:d.mkdir()
 else:raise NativeUnavailable('not_registered')
 if d.resolve()!=d or not plain(d):raise NativeUnavailable('file_conflict')
 return d
class _Exchange:
 # committed is the actual KTM result; verified is the post-commit readback.
 # A failed transaction never authorizes rollback of someone else's change.
 def __init__(self,committed=False,verified=False):
  self.committed,self.verified=committed is True,verified is True


class Registry:
 _lock=threading.RLock()
 @staticmethod
 def _key(browser):return REGISTRY[browser].replace('\\\\','\\')
 @staticmethod
 def _value(key):
  import winreg
  try:value,kind=winreg.QueryValueEx(key,None)
  except FileNotFoundError:return None
  if kind!=winreg.REG_SZ or type(value) is not str:return '<conflict>'
  return value
 def get(self,browser):
  import winreg
  try:
   with winreg.OpenKey(winreg.HKEY_CURRENT_USER,self._key(browser),0,winreg.KEY_READ) as key:return self._value(key)
  except FileNotFoundError:return None
 def compare_exchange(self,browser,expected,replacement,*,guard=lambda:True):
  # Exact default value in the fixed app-owned NativeMessagingHosts key.
  # KTM transaction prevents the ordinary read/SetValueEx cross-process
  # race. Unsupported/blocked transactions fail closed, never fallback.
  if browser not in REGISTRY or expected is not None and type(expected) is not str or replacement is not None and type(replacement) is not str:return _Exchange()
  with self._lock:
   if self.get(browser)!=expected or guard() is not True:return _Exchange()
   if expected is None and replacement is None:return _Exchange(False,True)
   if not self._transaction(self._key(browser),expected,replacement,guard):return _Exchange()
   try:verified=self.get(browser)==replacement
   except Exception:verified=False
   return _Exchange(True,verified)
 @classmethod
 def _transaction(cls,path,expected,replacement,guard):
  import ctypes,winreg
  from ctypes import wintypes as W
  P=ctypes.c_void_p
  try:
   ktm=ctypes.WinDLL('KtmW32',use_last_error=True)
   adv=ctypes.WinDLL('Advapi32',use_last_error=True)
   kernel=ctypes.WinDLL('Kernel32',use_last_error=True)
   def fn(dll,name,args,result):
    call=getattr(dll,name);call.argtypes=args;call.restype=result;return call
   create=fn(ktm,'CreateTransaction',[P,P,W.DWORD,W.DWORD,W.DWORD,W.DWORD,W.LPCWSTR],P)
   commit=fn(ktm,'CommitTransaction',[P],W.BOOL)
   rollback=fn(ktm,'RollbackTransaction',[P],W.BOOL)
   open_key=fn(adv,'RegOpenKeyTransactedW',[P,W.LPCWSTR,W.DWORD,W.DWORD,ctypes.POINTER(P),P,P],W.LONG)
   create_key=fn(adv,'RegCreateKeyTransactedW',[P,W.LPCWSTR,W.DWORD,W.LPWSTR,W.DWORD,W.DWORD,P,ctypes.POINTER(P),ctypes.POINTER(W.DWORD),P,P],W.LONG)
   close_key=fn(adv,'RegCloseKey',[P],W.LONG)
   close=fn(kernel,'CloseHandle',[P],W.BOOL)
  except (AttributeError,OSError,TypeError):return False
  if guard() is not True:return False
  transaction=create(None,None,0,0,0,5000,None)
  if not transaction or transaction==P(-1).value:return False
  key=P();committed=False
  try:
   # Predefined HKEY constants are sign-extended on 64-bit Windows.
   hkcu=P(ctypes.c_int32(int(winreg.HKEY_CURRENT_USER)).value)
   access=winreg.KEY_SET_VALUE|winreg.KEY_QUERY_VALUE
   if expected is None:
    disposition=W.DWORD()
    status=create_key(hkcu,path,0,None,0,access,None,ctypes.byref(key),ctypes.byref(disposition),transaction,None)
   else:status=open_key(hkcu,path,0,access,ctypes.byref(key),transaction,None)
   if status!=0 or not key.value:return False
   # Standard APIs on a transacted HKEY operate on its transaction view.
   if cls._value(key.value)!=expected or guard() is not True:return False
   if replacement is None:winreg.DeleteValue(key.value,'')
   else:winreg.SetValueEx(key.value,None,0,winreg.REG_SZ,replacement)
   if cls._value(key.value)!=replacement or guard() is not True:return False
   if close_key(key)!=0:return False
   key=P()
   if guard() is not True:return False
   committed=bool(commit(transaction))
   return committed
  except (OSError,ValueError,TypeError):return False
  finally:
   if key.value:close_key(key)
   if not committed:rollback(transaction)
   close(transaction)


def _manifest_body(host):
 return json.dumps({'name':HOST,'description':'JARVIS Browser Association','path':str(host),
    'type':'stdio','allowed_origins':[ORIGIN+'/']},ensure_ascii=True,sort_keys=True,indent=2).encode('utf8')


def _legacy_proof(dirpath):
 # Only canonical app-owned v1 names and byte-identical prior manifest are
 # eligible; never follow the arbitrary path supplied by the registry.
 host=dirpath/'NativeBrokerHost-v1.exe'
 manifest=dirpath/'browser-native-host.json'
 exact_file(manifest,_manifest_body(host),create=False)
 try:pinned(host,LEGACY_HOST_SHA)
 except Exception:raise NativeUnavailable('file_conflict') from None
 return manifest


class _RegistryChange:
 def __init__(self,registry,browser,dirpath,before,after):
  self.registry,self.browser,self.dirpath=registry,browser,dirpath
  self.before,self.after=before,after
 @property
 def legacy_upgrade(self):return self.before==str(self.dirpath/'browser-native-host.json')
 def rollback(self):
  # Only roll back our exact new value to the still-verified prior path or
  # absent default. Foreign/superseding writes remain untouched.
  try:
   current=self.registry.get(self.browser)
   if current==self.before:return True
   if current!=self.after:return False
   if self.before is not None and str(_legacy_proof(self.dirpath))!=self.before:return False
   receipt=self.registry.compare_exchange(self.browser,self.after,self.before)
   return (type(receipt) is _Exchange and receipt.committed and receipt.verified
     and self.registry.get(self.browser)==self.before)
  except Exception:return False


def prepare_host(data,browser,*,explicit,registry=None,source=None,guard=lambda:True,changes=None):
 if browser not in REGISTRY or not callable(guard) or guard() is not True:raise NativeUnavailable('consent')
 registry=registry or Registry();dirpath=directory(data,create=explicit is True)
 source=Path(source or ROOT/'NativeBrokerHost.exe').absolute()
 try:pinned(source,HOST_SHA)
 except Exception:raise NativeUnavailable() from None
 host=dirpath/'NativeBrokerHost-v2.exe';manifest=dirpath/'browser-native-host-v2.json'
 prior_manifest=dirpath/'browser-native-host.json'
 body=_manifest_body(host);old=registry.get(browser);target=str(manifest)
 if old not in (None,target,str(prior_manifest)):raise NativeUnavailable('registry_conflict')
 # Startup is read-only, including when v1 is present.
 if explicit is not True and old!=target:raise NativeUnavailable('not_registered')
 if old==str(prior_manifest):_legacy_proof(dirpath)
 if guard() is not True:raise NativeUnavailable('consent')
 exact_file(host,source.read_bytes(),create=explicit is True)
 exact_file(manifest,body,create=explicit is True)
 try:pinned(host,HOST_SHA)
 except Exception:raise NativeUnavailable('file_conflict') from None
 if guard() is not True:raise NativeUnavailable('consent')
 if old==target:
  if registry.get(browser)!=target:raise NativeUnavailable('registry_conflict')
  return host
 # Revalidate exact v1 proof immediately before transactional replacement.
 if old is not None and str(_legacy_proof(dirpath))!=old:raise NativeUnavailable('registry_conflict')
 change=_RegistryChange(registry,browser,dirpath,old,target)
 receipt=None
 try:
  if guard() is not True:raise NativeUnavailable('consent')
  receipt=registry.compare_exchange(browser,old,target,guard=guard)
  if type(receipt) is not _Exchange or not receipt.committed or not receipt.verified:raise NativeUnavailable('registry_conflict')
  if registry.get(browser)!=target:raise NativeUnavailable('registry_conflict')
  if guard() is not True:raise NativeUnavailable('consent')
 except Exception as exc:
  # Only an actual successful KTM commit belongs to this operation. A
  # transaction conflict never permits rollback of a competing exact value.
  if type(receipt) is _Exchange and receipt.committed:
   if not change.rollback():raise NativeUnavailable('revoke_unconfirmed') from None
  if isinstance(exc,NativeUnavailable):raise
  raise NativeUnavailable('unavailable') from None
 if changes is not None:changes.append(change)
 return host
class Policy:
 def __init__(self,read,write):self.read,self.write=read,write
 def enabled(self):
  return self.read(NATIVE_KEY,False) is True and self.read(MODE_KEY,False) is True
 def enable(self,browser):
  if browser not in REGISTRY:return False
  self.write(BROWSER_KEY,browser);self.write(MODE_KEY,True);self.write(NATIVE_KEY,True)
  return self.enabled() and self.read(BROWSER_KEY,None)==browser
 def disable(self):
  # Turn off durable native opt-in first. Never advertise revoke success
  # unless readback of independent disabled mode is explicit.
  try:
   self.write(NATIVE_KEY,False);self.write(MODE_KEY,False)
   return self.read(NATIVE_KEY,None) is False and self.read(MODE_KEY,None) is False
  except Exception:return False

class Service:
 def __init__(self,bridge,read,write,data,*,steam=False,registry=None,store=None,pipe_factory=NativePipeServer):
  self.bridge=bridge;self.policy=Policy(read,write);self.read=read;self.data=Path(data)
  self.registry=registry or Registry();self.store=store or CredentialStore((ROOT/'TrustCtl.exe').absolute(),steam=steam)
  self.pipe_factory=pipe_factory;self.lock=threading.RLock();self.authority=None;self.server=None
 def _start(self,host):
  if self.server is not None and self.server.thread is not None and self.server.thread.is_alive():
   return self.server.ready.is_set() and not self.server.failure
  binding=object();auth=Authority(self.store,self.policy,binding)
  # Old adapter has been disconnected before a new generation attaches.
  if self.authority is not None:self.authority.disable_now()
  auth.attach_bridge(self.bridge)
  self.bridge.set_native_authority(auth)
  server=self.pipe_factory(auth,binding,host,HOST_SHA)
  self.authority,self.server=auth,server
  return server.start()
 def resume(self):
  with self.lock:
   if not self.policy.enabled():return False
   browser=self.read(BROWSER_KEY,None)
   try:
    host=prepare_host(self.data,browser,explicit=False,registry=self.registry)
    return self._start(host)
   except Exception:return False
 def _has_approved_peer(self,browser):
  if self.policy.enabled() is not True or self.read(BROWSER_KEY,None)!=browser:return False
  try:peer=self.store.read()
  except Exception:return False
  return type(peer) is Association and peer.valid()
 def begin(self,browser,consent,guard=lambda:True):
  # Explicit Settings click only. A verified legacy migration of a still
  # approved same-browser record does not rotate its existing credential.
  # Normal v2 explicit reconnect still supports user-approved re-enrollment
  # if the browser discarded its local credential.
  if not callable(consent) or not callable(guard) or guard() is not True:raise NativeUnavailable('consent')
  with self.lock:
   changes=[];before_server=self.server
   try:
    host=prepare_host(self.data,browser,explicit=True,registry=self.registry,guard=guard,changes=changes)
    if guard() is not True or not self._start(host):raise NativeUnavailable()
    if guard() is not True:raise NativeUnavailable('consent')
    if changes and changes[-1].legacy_upgrade and self._has_approved_peer(browser):
     if guard() is not True:raise NativeUnavailable('consent')
     return True
    self.authority.arm_enrollment(consent,direct=True,activate=lambda:self.policy.enable(browser),guard=guard)
    if guard() is not True:
     self.authority.cancel_enrollment()
     raise NativeUnavailable('consent')
    return True
   except Exception as exc:
    # Do not revoke a previously existing authenticated server or persisted
    # record. A new failed setup can be closed without changing consent/key.
    if self.server is not before_server and self.server is not None:
     try:self.server.stop()
     except Exception:pass
     self.server=None
     if self.authority is not None:
      try:self.authority.disable_now()
      except Exception:pass
    if any(not change.rollback() for change in reversed(changes)):
     raise NativeUnavailable('revoke_unconfirmed') from None
    if isinstance(exc,NativeUnavailable):raise
    raise NativeUnavailable() from None
 def cancel_enrollment(self):
  # Called from UI visibility/replacement guards; generation invalidation is
  # quick and does not stop an already authenticated session.
  auth=self.authority
  if auth is not None:auth.cancel_enrollment()
 def disconnect_explicit(self):
  with self.lock:
   if self.authority is not None:self.authority.disable_now()
   disabled=self.policy.disable()
   if self.server is not None:self.server.stop()
   self.server=None
   try:self.bridge.stop()
   except Exception:pass
   if not disabled:return False
   try:
    peer=self.store.read()
    if peer is None:return True
    return self.store.revoke(peer.epoch,True) is True and self.store.read() is None
   except Exception:return False
 def shutdown(self):
  # App exit revokes only process session, never the durable approved link.
  with self.lock:
   if self.server is not None:self.server.stop()
   self.server=None
   if self.authority is not None:self.authority.disable_now()

_service=None
_lock=threading.RLock()
def get_service():
 global _service
 with _lock:
  if _service is None:
   from . import voice,browser_bridge
   from .paths import DATA_DIR
   _service=Service(browser_bridge._bridge,voice.opt,voice.setopt,DATA_DIR,steam=os.environ.get('JARVIS_STEAM_MODE')=='1')
  return _service
def resume_if_enabled():
 from . import voice
 if voice.opt(NATIVE_KEY,False) is not True:return False
 try:return get_service().resume()
 except Exception:return False
def shutdown():
 with _lock:
  if _service is not None:_service.shutdown()

