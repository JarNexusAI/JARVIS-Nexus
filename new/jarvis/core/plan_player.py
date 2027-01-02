"""One approved plan. No model, titles, history lookup, page text or persistent grants."""
from .assistant_media_plan import MediaSession, MEDIA_OPS, failure

class PlanPlayer:
    def __init__(self,steps,cancel):
        from .. import browser_bridge as bridge, task_context, task_cancel
        self.live=MediaSession(steps)
        self.cancel=cancel
        self.bridge=bridge
        self.owner=task_context.session
        self.token=self.owner.ticket()
        self.peer=None
        self.previous_doc=None
        self.invalid=True
        with self.owner.lock:
            if not self.owner.valid(self.token) or not self.owner._plan_active:return
            prior=self.owner._plan_pin
            lost_prior=self.owner.link_lost and prior is None
            self.owner._plan_pin=None
            self.owner.link_lost=True
            self.deadline=self.owner.until
        try:
            with bridge.bound_peer():
                self.peer=bridge.observation_epoch()
                if self._lost() or (lost_prior and self.live.expected=="current"):return
                self.live.bind(self._lost)
                target=self.live.target
                if (self._lost() or self.live.problem is not None or target is None
                        or not target.document_id):return
                if prior is not None:
                    old,peer,until,epoch=prior
                    # With a prior player, a generic clause is a reference, not
                    # permission to operate a different tab with similar text.
                    if self.live.expected=="current" or self.live.expected==old.site:
                        if (target!=old or peer!=self.peer or self.owner.clock()>=until
                                or not task_cancel.current(epoch)):return
                        self.deadline=min(self.deadline,until)
                self.invalid=False
        except Exception:pass

    def _lost(self):
        from .. import task_cancel,task_context
        return (self.cancel.is_set() or self.peer is None or not task_cancel.current(self.token[1])
                or self.owner is not task_context.session or not self.owner.valid(self.token)
                or not self.owner._plan_active or self.owner.clock()>=self.deadline
                or self.bridge.observation_epoch()!=self.peer)

    def _observe(self,stopped):
        current=self.live.target
        if (stopped() or current is None or not self.live.adapter.enabled()
                or self.live._tab_target(self.live.adapter.current()).identity!=current.identity
                or stopped()):return None
        state,error=self.live._probe(current,stopped)
        if error or not state or stopped():return None
        if self.live.target.document_id==self.previous_doc:return None
        return state

    def execute(self,step,stop,*,cancel_events):
        def stopped():return stop() or self._lost()
        if self.invalid:return self.live.problem or failure("stale")
        try:
            with self.bridge.bound_peer():
                if stopped():return failure("cancel")
                if self.live.target.document_id is None:
                    # Only an exact confirmed next episode can change document.
                    if self.previous_doc is None or not self._observe(stopped):return failure("stale")
                old=self.live.target
                result=self.live.execute(step,stopped,cancel_events=cancel_events)
                if stopped():return failure("cancel")
                if step.op=="spn_next" and type(result) is dict and result.get("ok") is True:
                    self.previous_doc=old.document_id
                return result
        except Exception:
            self.invalid=True
            return failure("stale")

    def retain(self,view):
        """Never derive authority from a receipt alone. Fresh read-only check or discard."""
        if self.invalid or not view.terminal or view.reason:return
        if not view.states or any(state!="done" for state in view.states):return
        # An independent clock/date answer cannot change the selected player.
        tail=next((s.op for s in reversed(view.steps) if s.op not in ("time","date")),None)
        if tail not in MEDIA_OPS:return
        try:
            with self.bridge.bound_peer():
                if self._lost():return
                # Keep the short, literal status even when refreshing authority fails.
                state=self._observe(self._lost)
                if not state or self._lost():return
                operations=[]
                for step in view.steps:
                    if step.op=="spn_next":operations=[]
                    elif step.op in MEDIA_OPS:operations.append(step.op)
                last=next((x for x in reversed(operations) if x in ("media_play","media_pause")),None)
                if last=="media_pause" and state["paused"] is not True:return
                if last=="media_play" and (state["paused"] or state["ended"]):return
                if "media_fullscreen" in operations and not state["fullscreen"]:return
                target=self.live.target
                if not target.document_id or target.site not in ("youtube","spn"):return
                s=self.owner
                with s.lock:
                    if self._lost() or s.player is not None:return
                    s.player,s.peer=self.live,self.peer
                    s.ordinal=None
                    s.player_until=self.deadline
                    s.paused=last=="media_pause"
                    s.blocked=True
                    s.link_lost=False
                    s._plan_active=False
                    s.status="confirmed"
                    s.last="series" if target.site=="spn" else "video"
        except Exception:
            # A missing optional observation never relaunches a completed action.
            return
