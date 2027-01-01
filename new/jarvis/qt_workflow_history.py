"""Bounded local draft history. No persistence or runner access."""
from __future__ import annotations
import json
import math

class GraphHistory:
    MAX_ENTRIES=30
    MAX_STATE_BYTES=2_000_000
    MAX_TOTAL_BYTES=8_000_000
    def __init__(self,max_nodes=100,max_edges=200):
        self.max_nodes=max_nodes;self.max_edges=max_edges
        self.undo_stack=[];self.redo_stack=[]
    def clear(self):
        self.undo_stack.clear();self.redo_stack.clear()
    def clear_redo(self):self.redo_stack.clear()
    def _valid(self,s):
        if not isinstance(s,dict) or set(s)!={"workflow_id","nodes","edges","groups","selected","selected_ids","source","target","params_text","params_dirty","params_first"}:return False
        if (not isinstance(s["workflow_id"],str) or not s["workflow_id"] or
                not isinstance(s["params_text"],str) or len(s["params_text"])>self.MAX_STATE_BYTES
                or type(s["params_dirty"]) is not bool or type(s["params_first"]) is not bool
                or (s["params_first"] and not s["params_dirty"])):return False
        nodes,edges,groups=s["nodes"],s["edges"],s["groups"]
        if (not isinstance(nodes,list) or len(nodes)>self.max_nodes or
            not isinstance(edges,list) or len(edges)>self.max_edges or
            not isinstance(groups,list) or len(groups)>50):return False
        ids=set()
        kinds={"command","wait","notify","condition","repeat","variable","parallel"}
        for n in nodes:
            if (not isinstance(n,dict) or not isinstance(n.get("id"),str) or
                not n["id"] or n["id"] in ids or n["id"]=="trigger" or n.get("kind") not in kinds or
                not isinstance(n.get("params"),dict) or not isinstance(n.get("title"),str)):
                return False
            if any(type(n.get(k)) not in (int,float) or not math.isfinite(n[k]) for k in ("x","y")):return False
            ids.add(n["id"])
        incoming=set();outgoing={}
        for edge in edges:
            if not isinstance(edge,dict) or set(edge)!={"from","to"}:return False
            a,b=edge["from"],edge["to"]
            if not isinstance(a,str) or not isinstance(b,str) or (a not in ids and a!="trigger") or b not in ids or a==b or b in incoming:return False
            if a!="trigger" and a in outgoing:return False
            if a!="trigger":outgoing[a]=b
            incoming.add(b)
        for start in outgoing:
            visited=set();cursor=start
            while cursor in outgoing:
                if cursor in visited:return False
                visited.add(cursor);cursor=outgoing[cursor]
        for g in groups:
            if not isinstance(g,dict) or not isinstance(g.get("node_ids"),list):return False
            if any(not isinstance(i,str) or i not in ids for i in g["node_ids"]):return False
        choices=ids|{"trigger",None}
        if (not isinstance(s["selected_ids"],list) or
            any(not isinstance(i,str) or i not in choices for i in s["selected_ids"])):return False
        if any(s[k] is not None and (not isinstance(s[k],str) or s[k] not in choices)
               for k in ("selected","source","target")):return False
        return True
    def pack(self,state):
        try:
            if not self._valid(state):return None
            raw=json.dumps(state,ensure_ascii=True,allow_nan=False,separators=(",",":")).encode("ascii")
            return raw if len(raw)<=self.MAX_STATE_BYTES else None
        except (ValueError,TypeError,OverflowError,RecursionError,KeyError):return None
    def unpack(self,raw,workflow_id):
        if not isinstance(raw,bytes) or len(raw)>self.MAX_STATE_BYTES:return None
        try:s=json.loads(raw)
        except (ValueError,TypeError,RecursionError):return None
        try:return s if self._valid(s) and s["workflow_id"]==workflow_id else None
        except (ValueError,TypeError,OverflowError,KeyError):return None
    def _trim(self):
        while len(self.undo_stack)+len(self.redo_stack)>self.MAX_ENTRIES or sum(map(len,self.undo_stack))+sum(len(x[0]) for x in self.redo_stack)>self.MAX_TOTAL_BYTES:
            stack=self.undo_stack if self.undo_stack else self.redo_stack
            if not stack:break
            stack.pop(0)
    def record(self,before,after):
        if before is None or after is None:
            self.clear();return False
        if before==after:return True
        self.clear_redo();self.undo_stack.append(before);self._trim();return True
    def undo(self,current):
        if current is None or not self.undo_stack:return None
        item=self.undo_stack.pop();self.redo_stack.append((current,False));self._trim();return item
    def redo(self,current):
        if current is None or not self.redo_stack:return None
        item,pending=self.redo_stack.pop()
        if not pending:self.undo_stack.append(current)
        self._trim();return item
    def undo_pending(self,before,current):
        if before is None or current is None:return None
        self.redo_stack.append((current,True));self._trim();return before
