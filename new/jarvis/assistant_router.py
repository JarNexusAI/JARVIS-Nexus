"""Russian routing rules shared by typed input and the final ASR transcript."""
import re
from .core.assistant_plan import literal_steps, normalize, split, match, Step, constrained, action_like, compound_hint, requires_plan, legacy_choice_data, routing_parse_scope

CHAT=re.compile(r"^(?:привет\w*|здравствуй\w*|доброе утро|добрый (?:день|вечер)|поговор\w*|расскажи|объясни|почему|зачем|что такое|как|когда|где|сколько|кто|како\w*|какие|чем|подскажи|придумай|сочини|предложи|помоги|посоветуй|порекомендуй|назови|давай|поболтаем|поговорим|мне|можешь|ты|я|спасибо|а (?:если|что|почему|как)|у меня)\b")
COMMAND=re.compile(r"^(?:включи|выключи|открой|запусти|скачай|запиши|выполни|закрой|сверни|покажи|перейди|найди|поставь|дай|создай|отправь|переключи|удали|перезагрузи|заблокируй|напомни|добавь|установи|громкость|сделай|останови|таймер|будильник|повтори)\b")
PRONOUN=re.compile(r"^(?:(?:а )?теперь )?(?:сверни|закрой|открой)(?: его| ее)?$")
TRAILER=re.compile(r"^найди (?:на ютубе )?трейлер (первого|второго|третьего|четвертого|пятого)(?: фильма)?$")
CONFIRM="выполни план"
# Exact legacy player phrases, verified against youtube.VIDEO_FULLSCREEN_PHRASES.
MEDIA_CORE=frozenset(('разверни видео на весь экран', 'разверни видео на полный экран', 'разверни видео в полный экран', 'разверни ролик на весь экран', 'полноэкранный режим видео', 'переведи видео в полноэкранный режим'))
# Exact PiP requests require a deterministic manual-only response from
# youtube._youtube_control; no model, generic video or inferred target.
PIP_MANUAL_CORE=frozenset(("картинка в картинке","включи картинку в картинке","режим картинка в картинке","плеер поверх окон"))
# Exact established Discord/RustCord instructions remain native in dialogue.
# The existing client adapter still owns confirmation and action verification.
CHAT_CLIENT_CORE=frozenset(("включи демонстрацию экрана","выключи демонстрацию экрана","выключи микрофон","включи микрофон","переключи микрофон в дискорде","переключи наушники в дискорде","переключи звук в дискорде"))
from . import assistant_preferences as preference_model
FIELDS=preference_model.FIELDS

def preferences(values):
    return preference_model.sanitize(values)


def numbered(text):
    result={}
    for num,title in re.findall(r'(?m)^\s*([1-5])[.)]\s*([^\n]+)',text):
        value=re.split(r"\s+[—–-]\s+|\s+\(",title)[0].strip(' "«»“”.')
        if num in result:return {}
        if re.fullmatch(r"[\w -]{1,72}",value):result[num]=value
    return result


def reference(text,items):
    requested=TRAILER.fullmatch(normalize(text))
    if not requested:return ()
    keys=("первого","второго","третьего","четвертого","пятого")
    title=items.get(str(keys.index(requested[1])+1))
    if not title:return ()
    return literal_steps("найди на ютубе трейлер "+title)


def revise(steps,text):
    change=match(re.sub(r"^(?:нет|лучше|измени|исправь)[ ,]+","",normalize(text)))
    if change and sum(s.op==change.op for s in steps)==1 and change.op=="volume":
        return tuple(Step(change.op,change.arg,s.requires,s.condition) if s.op==change.op else s for s in steps)
    return ()


def route(text,mode,*,reserved,continuing=False):
    clean=normalize(text)
    # Mixed action data always stays on the direct host path. Exact
    # custom/alias priority is independently repeated at host admission.
    from .core.mixed_plan_intent import classify as mixed_classify
    if mixed_classify(text).status!="not_ours":return "core"
    # Preserve the original explicit bookmark/share teaching commands.
    from . import task_memory_history
    from . import semantic_memory
    if semantic_memory.request(text) or task_memory_history.is_request(text):return "core"
    if preference_model.legacy_action(text):return "core"
    if preference_model.request(text) is not None:return "memory"
    if mode not in ("auto","dialog"):return "core"
    if preference_model.request(text,general=True) is not None:return "memory"
    from . import task_context,volume_restore,action_links
    from . import automatic_memory
    if action_links.intent(text,task_context.session) or automatic_memory.audio_request(text):return "core"
    if task_context.session.intent(text) or volume_restore.is_request(text) or clean in volume_restore.RELATIVE:return "core"
    if TRAILER.fullmatch(clean) or PRONOUN.fullmatch(clean):return "reference"
    if clean in MEDIA_CORE or clean in ("на весь экран","выйди из полного экрана") or clean in CHAT_CLIENT_CORE:return "core"
    # Exact user-defined triggers retain priority; never let a compound or
    # conditional request fall through to a broad legacy action matcher.
    if reserved(clean):return "core"
    if clean in PIP_MANUAL_CORE:return "core"
    from . import spn_direct_episode
    if spn_direct_episode.parse(text) is not None:return "core"
    from . import clock_intent,math_intent,youtube_search_intent,schedule_command
    if clock_intent.intent(text) is not None:return "clock"
    if math_intent.intent(text) is not None:return "math"
    if schedule_command.is_request(text):return "core"
    if youtube_search_intent.new_tab_reserved(text) or youtube_search_intent.playback_request(text):return "core"
    if youtube_search_intent.is_request(text):
        return "core" if youtube_search_intent.ordinal_request(text) or youtube_search_intent.ambiguous_ordinal_request(text) or youtube_search_intent.query(text) is not None else "plan"
    from . import youtube_followup,youtube_result_intent
    if youtube_result_intent.parse(text) is not None:return "core"
    # Exact title-free follow-ups must reach the safe command clarification,
    # even during conversational continuation. No model may guess a title.
    if youtube_followup.intent(text) is not None:return "core"
    if legacy_choice_data(text):return "core"
    from . import reminder_command
    if reminder_command.command_body(text) is not None:return "core"
    parts=split(clean)
    # Existing one-shot timer/alarm syntax keeps its direct path; no second
    # independently matched action is admitted by that exception.
    if len(parts)<=1 and re.match(r"^(?:(?:поставь|установи|создай|запусти|включи) )?(?:таймер|будильник)\b",clean):return "core"
    # Explicit polite single native requests must not be stranded by the
    # typed planner's intentionally broad extended-head protection. Preserve
    # any already-grounded literal/semantic proposal and its confirmation.
    from . import native_single_intent
    if native_single_intent.recover(text) is not None:return "core"
    if constrained(clean) and action_like(clean):return "plan"
    if len(parts)>1:
        if literal_steps(clean):return "plan"
        if action_like(clean) or not CHAT.match(clean) or (mode=="dialog" and any(COMMAND.match(part) for part in parts)):return "plan"
    if literal_steps(clean):return "plan" if requires_plan(clean) else "core"
    if compound_hint(clean):return "plan"
    from .core.qwen_multigraph import review_steps
    if review_steps(text):return "plan"
    from .core.qwen_proposal import compile_proposal
    if compile_proposal(text) is not None:return "qwen_proposal_auto"
    # This is the existing Auto-mode native command parser, not model action
    # admission. Explicit single imperatives keep the same legacy safeguards in
    # dialogue mode after all conditional/compound/choice guards above.
    if COMMAND.match(clean):return "core"
    if CHAT.match(clean) or continuing or clean.startswith(("ну ","а ")):return "chat"
    return "chat" if mode=="dialog" else "core"

# Memo lifetime is exactly one synchronous routing request.
route=routing_parse_scope(route)
