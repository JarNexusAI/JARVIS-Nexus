from contextlib import contextmanager
from threading import Lock
from . import task_cancel

# Fixed generic activity text only, never raw user/assistant or tool data.
_LABELS={
 "admit":"\u041f\u0440\u0438\u043d\u0438\u043c\u0430\u044e \u043a\u043e\u043c\u0430\u043d\u0434\u0443",
 "execute":"\u0412\u044b\u043f\u043e\u043b\u043d\u044f\u044e \u043a\u043e\u043c\u0430\u043d\u0434\u0443",
 "youtube":"\u0420\u0430\u0431\u043e\u0442\u0430\u044e \u0441 YouTube",
 "series":"\u0423\u043f\u0440\u0430\u0432\u043b\u044f\u044e \u0441\u0435\u0440\u0438\u0430\u043b\u043e\u043c",
 "schedule":"\u041d\u0430\u0441\u0442\u0440\u0430\u0438\u0432\u0430\u044e \u0440\u0430\u0441\u043f\u0438\u0441\u0430\u043d\u0438\u0435",
 "screen":"\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u044e \u044d\u043a\u0440\u0430\u043d",
 "volume":"\u041d\u0430\u0441\u0442\u0440\u0430\u0438\u0432\u0430\u044e \u0433\u0440\u043e\u043c\u043a\u043e\u0441\u0442\u044c",
 "workflow":"\u0412\u044b\u043f\u043e\u043b\u043d\u044f\u044e \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u0439",
 "result":"\u041e\u0431\u0440\u0430\u0431\u0430\u0442\u044b\u0432\u0430\u044e \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442",
 "listen":"\u0421\u043b\u0443\u0448\u0430\u044e \u043a\u043e\u043c\u0430\u043d\u0434\u0443",
 "speak":"\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u043e\u0436\u0443 \u0437\u0432\u0443\u043a",
 "model_prepare":"\u0413\u043e\u0442\u043e\u0432\u043b\u044e \u043c\u043e\u0434\u0435\u043b\u044c",
 "model_check":"\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u044e \u043c\u043e\u0434\u0435\u043b\u044c",
 "model_load":"\u0417\u0430\u0433\u0440\u0443\u0436\u0430\u044e \u043c\u043e\u0434\u0435\u043b\u044c",
 "model_answer":"\u0413\u043e\u0442\u043e\u0432\u043b\u044e \u043e\u0442\u0432\u0435\u0442",
 "plan":"\u0412\u044b\u043f\u043e\u043b\u043d\u044f\u044e \u043f\u043b\u0430\u043d",
 "plan_wait":"\u041f\u043b\u0430\u043d \u043d\u0430 \u043f\u0430\u0443\u0437\u0435",
 "plan_build":"\u0421\u043e\u0441\u0442\u0430\u0432\u043b\u044f\u044e \u043f\u043b\u0430\u043d",
}
_NATIVE=frozenset(("admit","execute","youtube","series","schedule","screen","volume","workflow","result"))
_lock=Lock()
_owned=None

class Activity:
 def __init__(self,generation):
  self.generation=generation;self.phase="admit"
 def set(self,key):
  if type(key) is not str or key not in _NATIVE:return
  with _lock:
   if _owned is self and task_cancel.current(self.generation) and task_cancel.admitted():self.phase=key

@contextmanager
def scope(source):
 global _owned
 generation=task_cancel.generation()
 receipt=Activity(generation)
 installed=False
 with _lock:
  if (source in ("chat","voice") and _owned is None
      and task_cancel.current(generation) and task_cancel.admitted()):
   _owned=receipt;installed=True
 try:yield receipt
 finally:
  if installed:
   with _lock:
    if _owned is receipt:_owned=None

def native_snapshot():
 with _lock:
  own=_owned
  if own is not None and task_cancel.current(own.generation):
   return own.generation,own,own.phase
 return None

def label(key):
 return _LABELS.get(key,"") if type(key) is str else ""

def model_phase(dialog):
 if dialog is None:return None
 token=getattr(dialog,"token",None)
 if token is None or token.is_set():return None
 control=getattr(dialog,"control",None)
 if getattr(dialog,"running",False) and control is not None:
  view=control.snapshot()
  if getattr(view,"terminal",True):return None
  if getattr(view,"paused",False):return token,"plan_wait"
  active=getattr(view,"active",None)
  if type(active) is int and 0<=active<len(view.steps):
   if getattr(view.steps[active],"op",None)=="volume":return token,"volume"
  return token,"plan"
 session=getattr(dialog,"session",None)
 turn=getattr(dialog,"turn",None)
 if session is None or not getattr(session,"busy",False) or turn is None:return None
 actual=getattr(turn,"prepare",turn)
 cancel=getattr(actual,"cancel",None)
 if cancel is None or cancel.is_set():return None
 state=getattr(session,"state",None)
 if state in ("starting","checking","loading"):
  return token,{"starting":"model_prepare","checking":"model_check","loading":"model_load"}[state]
 if state!="thinking":return None
 profile=getattr(actual,"profile",None)
 if type(profile) is dict and (profile.get("_plan") is True or profile.get("_proposal") is True):
  return token,"plan_build"
 return token,"model_answer"
