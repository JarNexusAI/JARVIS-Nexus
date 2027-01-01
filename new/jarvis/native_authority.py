"""Native association authority, isolated integration stage.

Only a registered OS-native broker may create a Channel. No direct HTTP path.
Credential store and durable opt-in policy are explicit injected adapters;
the app must not enable this service until they are wired and verified.
"""
from dataclasses import dataclass,field
import hashlib,hmac,re,secrets,threading,time
from pathlib import Path

# Native frame/HMAC schema version stays pinned to the installed v2 broker.
# Package version below attests the new HTTP/media capability wire separately.
PROTOCOL='jarvis-native-association-v1';VERSION='1.0.16';PACKAGE_VERSION='1.0.18'
EXTENSION='jhmoloknafpfdnkfiolbaoclhglogmnk'
ORIGIN='chrome-extension://'+EXTENSION
PROFILE=re.compile(r'[A-Za-z0-9_-]{32}\Z')
CLIENT=re.compile(r'[A-Za-z0-9_-]{32,96}\Z')
HEX=re.compile(r'[a-f0-9]{64}\Z')
NUMBER=re.compile(r'[1-9][0-9]{0,9}\Z')
TTL=30.;MAX_PENDING=8;MAX_GRANTS=4
ERRORS=frozenset(('APP_OFFLINE','DENIED','BUSY','EXPIRED','PEER_MISMATCH','NOT_ASSOCIATED','REVOKE_UNCONFIRMED','WINDOW_UNAVAILABLE','PROTOCOL_MISMATCH','NATIVE_FRAME_REJECTED'))
class Refused(Exception):
 def __init__(self,code):super().__init__(code if code in ERRORS else 'DENIED')
def match(pattern,v):return type(v) is str and pattern.fullmatch(v) is not None
def ident(v):return match(NUMBER,v) and 0<int(v)<=2**31-1
def proof(key,domain,fields):
 if type(key) is not bytes or len(key)!=32 or domain not in ('server','client','revoke') or not all(type(x) is str and x.isascii() and '|' not in x for x in fields):raise Refused('DENIED')
 return hmac.new(key,('|'.join((PROTOCOL,domain,*fields))).encode('ascii'),hashlib.sha256).hexdigest()
@dataclass(frozen=True,repr=False)
class Association:
 profile:str;extension:str;epoch:str;key:bytes=field(repr=False)
 def valid(self):return match(PROFILE,self.profile) and self.extension==EXTENSION and match(HEX,self.epoch) and type(self.key) is bytes and len(self.key)==32
@dataclass(frozen=True,repr=False)
class Channel:
 binding:object;origin:str
@dataclass(frozen=True,repr=False)
class Request:
 op:str;profile:str;client:str;window:str;tab:str;nonce:str;purpose:str='';client_proof:str=field(default='',repr=False)
 def target(self):return (self.client,self.window,self.tab)
def parse(v):
 if type(v) is not dict or not all(type(k) is str and type(x) is str for k,x in v.items()):raise Refused('NATIVE_FRAME_REJECTED')
 keys={'op','profile','client','window','tab','nonce','version','protocol'}
 op=v.get('op')
 if op=='challenge':keys.add('purpose')
 elif op in ('complete','revoke'):keys.add('proof')
 elif op!='enroll':raise Refused('NATIVE_FRAME_REJECTED')
 if set(v)!=keys or v['version']!=VERSION or v['protocol']!=PROTOCOL:raise Refused('PROTOCOL_MISMATCH')
 if not match(PROFILE,v['profile']) or not match(CLIENT,v['client']) or not ident(v['window']) or not ident(v['tab']) or not match(HEX,v['nonce']):raise Refused('NATIVE_FRAME_REJECTED')
 purpose=v.get('purpose','')
 if op=='challenge' and purpose not in ('pair','revoke'):raise Refused('NATIVE_FRAME_REJECTED')
 if op in ('complete','revoke') and not match(HEX,v['proof']):raise Refused('NATIVE_FRAME_REJECTED')
 return Request(op,v['profile'],v['client'],v['window'],v['tab'],v['nonce'],purpose,v.get('proof',''))
@dataclass(frozen=True,repr=False)
class Challenge:
 channel:Channel;request:Request;epoch:str;server_nonce:str;expires:float
 def fields(self):
  r=self.request;return (r.profile,EXTENSION,VERSION,self.epoch,r.nonce,self.server_nonce,r.client,r.window,r.tab,r.purpose)
@dataclass(frozen=True,repr=False)
class Grant:
 token:object
class Authority:
 """One approved profile; process generation + durable policy gate.
    
    store.read() returns Association or None, store.epoch() returns latest
    active/tombstone epoch, install/revoke compare expected epoch and must
    durably read back; secret access never through public status.
    policy.enabled() reflects separate persisted consent; disable() MUST
    persist false and verify readback before revocation is reported.
    Local consent callback takes only public profile/window/tab and replacement
    flag; it must show one visible direct confirmation, never execute a plan.
    """
 def __init__(self,store,policy,broker_binding,clock=time.monotonic):
  self.store,self.policy,self.broker_binding,self.clock=store,policy,broker_binding,clock
  self.lock=threading.RLock();self.snapshot=None;self.pending={};self.grants={};self.enroll_slot=None;self.bridge=None
  self.generation=0;self.blocked=False;self.revoking=False
 def attach_bridge(self,bridge):
  if self.bridge is not None:raise Refused('BUSY')
  self.bridge=bridge
 def _enabled(self):
  try:return not self.blocked and self.policy.enabled() is True
  except Exception:return False
 def _channel(self,channel):
  if type(channel) is not Channel or channel.binding is not self.broker_binding or channel.origin!=ORIGIN:raise Refused('DENIED')
 def channel(self,binding,origin):
  if binding is not self.broker_binding or origin!=ORIGIN:raise Refused('DENIED')
  return Channel(binding,origin)
 def _record(self):
  if not self._enabled():raise Refused('NOT_ASSOCIATED')
  try:a=self.store.read()
  except Exception:raise Refused('NOT_ASSOCIATED') from None
  if type(a) is not Association or not a.valid():raise Refused('NOT_ASSOCIATED')
  return a
 def _expire(self):
  now=self.clock()
  self.pending={k:c for k,c in self.pending.items() if c.expires>now}
  self.grants={k:(b,t) for k,(b,t) in self.grants.items() if t>now}
  if self.enroll_slot is not None and self.enroll_slot[1]<=now:self.enroll_slot=None
 def arm_enrollment(self,consent,*,direct,activate=None,guard=None):
  # Must be invoked by an exact local UI action, never by the native request.
  if direct is not True or not callable(consent) or activate is not None and not callable(activate) or guard is not None and not callable(guard):raise Refused('DENIED')
  with self.lock:
   self._expire()
   if self.enroll_slot is not None or self.revoking:raise Refused('BUSY')
   try:enabled=self.policy.enabled() is True
   except Exception:enabled=False
   if guard is not None and guard() is not True:raise Refused('DENIED')
   # A disabled prior credential must NEVER authenticate just because an
   # enrollment dialog is pending. Enable only after confirmed new CAS.
   if not enabled and activate is None:raise Refused('DENIED')
   self.blocked=not enabled;self.generation+=1
   self.enroll_slot=(consent,self.clock()+TTL,self.generation,activate,guard)
 def cancel_enrollment(self):
  # Does not revoke an already approved persistent connection, only the
  # pending local approval generation and unconsumed arm.
  with self.lock:
   self.generation+=1;self.enroll_slot=None
 def enroll(self,channel,r):
  with self.lock:
   self._channel(channel);self._expire()
   if self.enroll_slot is None:raise Refused('DENIED')
   consent,deadline,generation,activate,guard=self.enroll_slot;self.enroll_slot=None
   try:old=self.store.epoch()
   except Exception:raise Refused('DENIED') from None
  # Real GUI confirmation may wait; never hold authority/Bridge lock while
  # interacting with the GUI. Record state is revalidated via durable CAS.
  try:approved=consent(r.profile,int(r.window),int(r.tab),old is not None) is True
  except Exception:approved=False
  with self.lock:
   if not approved or generation!=self.generation or self.clock()>=deadline or self.revoking or guard is not None and guard() is not True:raise Refused('DENIED')
   new=Association(r.profile,EXTENSION,secrets.token_hex(32),secrets.token_bytes(32))
   # Invalidate all old in-memory grants before replacing durable identity.
   self.snapshot=None;self.pending.clear();self.grants.clear()
   self.blocked=True
   try:
    if self.store.install(new,old,True) is not True:raise Refused('DENIED')
    a=self.store.read()
    if a!=new:raise Refused('DENIED')
    if generation!=self.generation or guard is not None and guard() is not True:raise Refused('DENIED')
    # Native opt-in is persisted only after the new approved credential.
    if activate is not None and activate() is not True:raise Refused('DENIED')
    if self.policy.enabled() is not True or generation!=self.generation or guard is not None and guard() is not True:raise Refused('DENIED')
   except Exception:
    # A post-write STOP/uncertain activation is never reported as success.
    self.snapshot=None
    try:self.policy.disable()
    except Exception:pass
    try:
     current=self.store.read()
     if current==new:self.store.revoke(new.epoch,True)
    except Exception:pass
    raise Refused('DENIED') from None
   self.blocked=False;self.snapshot=(a.profile,a.epoch)
   return {'status':'enrolled','epoch':a.epoch,'credential':a.key.hex()}
 def challenge(self,channel,r):
  with self.lock:
   self._channel(channel);self._expire();a=self._record()
   if r.profile!=a.profile:raise Refused('PEER_MISMATCH')
   if len(self.pending)>=MAX_PENDING:raise Refused('BUSY')
   nonce=secrets.token_hex(32)
   if nonce in self.pending:raise Refused('BUSY')
   c=Challenge(channel,r,a.epoch,nonce,self.clock()+TTL);self.pending[nonce]=c
   return {'status':'challenge','epoch':a.epoch,'server_nonce':nonce,'server_proof':proof(a.key,'server',c.fields())}
 def _finish(self,channel,r,purpose):
  self._channel(channel);self._expire()
  c=self.pending.get(r.nonce)
  if c is None or c.channel is not channel:raise Refused('EXPIRED')
  self.pending.pop(r.nonce)
  a=self._record()
  if (c.epoch!=a.epoch or c.request.profile!=r.profile or a.profile!=r.profile or c.request.target()!=r.target()
      or c.request.purpose!=purpose or not hmac.compare_digest(proof(a.key,'client' if purpose=='pair' else 'revoke',c.fields()),r.client_proof)):
   raise Refused('DENIED')
  return a
 def complete(self,channel,r):
  with self.lock:
   a=self._finish(channel,r,'pair')
   if len(self.grants)>=MAX_GRANTS or self.bridge is None:raise Refused('BUSY')
   self.snapshot=(a.profile,a.epoch)
   grant=Grant(object())
   b={'origin':ORIGIN,'profile':a.profile,'clientId':r.client,'windowId':int(r.window),'tabId':int(r.tab),'epoch':a.epoch,'version':PACKAGE_VERSION}
   self.grants[grant.token]=(b,self.clock()+TTL)
  # Bridge takes its lock then calls consume(); never hold our lock while calling Bridge.
  try:ticket=self.bridge.issue_native_ticket(grant)
  except Exception:
   with self.lock:self.grants.pop(grant.token,None)
   raise Refused('BUSY') from None
  if not match(CLIENT,ticket):raise Refused('DENIED')
  return {'status':'bound','ticket':ticket}
 def consume(self,grant):
  if type(grant) is not Grant:return None
  with self.lock:
   self._expire()
   item=self.grants.pop(grant.token,None)
   if item is None:return None
   b,_=item
   return dict(b) if self.current(b) else None
 def current(self,binding):
  # Fast in-memory fence, no disk access, GUI, or reentrant Bridge calls.
  # Snapshot assignments and reads are atomic for CPython. Policy changes
  # must call disable_now() before performing mutable external work.
  return (type(binding) is dict and self.snapshot is not None
      and (binding.get('profile'),binding.get('epoch'))==self.snapshot)
 def disable_now(self):
  with self.lock:
   self.blocked=True;self.generation+=1;self.snapshot=None;self.pending.clear();self.grants.clear();self.enroll_slot=None
  if self.bridge is not None:self.bridge.disconnect()
 def revoke(self,channel,r):
  with self.lock:
   a=self._finish(channel,r,'revoke')
   self.revoking=True;self.blocked=True;self.generation+=1;self.snapshot=None;self.pending.clear();self.grants.clear();self.enroll_slot=None
  if self.bridge is not None:self.bridge.disconnect()
  # Fail closed before durable revocation: independent persisted opt-in must
  # be set disabled; no automatic re-enable on a later restart if store fails.
  try:
   if self.policy.disable() is not True or self.policy.enabled() is not False:raise Refused('REVOKE_UNCONFIRMED')
   if self.store.revoke(a.epoch,True) is not True or self.store.read() is not None:raise Refused('REVOKE_UNCONFIRMED')
  except Exception:raise Refused('REVOKE_UNCONFIRMED') from None
  finally:
   with self.lock:self.revoking=False
  return {'status':'revoked'}
 def handle(self,channel,raw):
  try:
   r=parse(raw);return getattr(self,r.op)(channel,r)
  except Refused as e:return {'status':'error','code':str(e)}
  except Exception:return {'status':'error','code':'DENIED'}

