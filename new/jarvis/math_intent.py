"""Exact, bounded local arithmetic read. Never eval, open apps or interpret model text."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
import re

# Only unambiguous cardinals 0..99. No inflected quantities, units or compounds.
_SMALL=("ноль","один","два","три","четыре","пять","шесть","семь","восемь","девять","десять",
        "одиннадцать","двенадцать","тринадцать","четырнадцать","пятнадцать","шестнадцать",
        "семнадцать","восемнадцать","девятнадцать")
_TENS=("двадцать","тридцать","сорок","пятьдесят","шестьдесят","семьдесят","восемьдесят","девяносто")
_NUMBERS={x:i for i,x in enumerate(_SMALL)}
_NUMBERS.update({"нуль":0,"одна":1,"одно":1,"две":2})
for _n,_t in enumerate(_TENS,2):
    _NUMBERS[_t]=10*_n
    _NUMBERS.update({_t+" "+_s:10*_n+_i for _i,_s in enumerate(_SMALL[1:10],1)})
_WORDS="(?:"+"|".join(re.escape(x) for x in sorted(_NUMBERS,key=len,reverse=True))+")"
_DIGIT=r"[+\-−]?[0-9]{1,9}(?:[.,][0-9]{1,6})?"
_OPERAND=rf"(?:{_DIGIT}|(?:минус )?{_WORDS})"
_HEAD=re.compile(r"(?:сколько будет|сколько получится|сколько составит|посчитай|вычисли|рассчитай)\s+(.+)\Z")
_BODY=re.compile(rf"(?P<a>{_OPERAND})(?:\s*(?P<symbol>[+\-−×*/÷])\s*|\s+(?P<word>плюс|минус|умножить на|разделить на|поделить на)\s+)(?P<b>{_OPERAND})\Z")
_OPS={"+":"+","плюс":"+","-":"-","−":"-","минус":"-","×":"*","*":"*","умножить на":"*","/":"/","÷":"/","разделить на":"/","поделить на":"/"}

@dataclass(frozen=True)
class Calculation:
    left: Decimal
    operator: str
    right: Decimal

def _operand(s):
    if s.startswith("минус "):return -Decimal(_NUMBERS[s[6:]])
    if s in _NUMBERS:return Decimal(_NUMBERS[s])
    return Decimal(s.replace("−","-").replace(",","."))

def intent(raw):
    if type(raw) is not str or not 1<=len(raw)<=180 or not raw.isprintable():return None
    t=" ".join(raw.casefold().replace("ё","е").split()).rstrip(" .!?")
    h=_HEAD.fullmatch(t)
    if h is None:return None
    m=_BODY.fullmatch(h[1])
    if m is None:return None
    return Calculation(_operand(m["a"]),_OPS[m["symbol"] or m["word"]],_operand(m["b"]))

def _fmt(value):
    if not value:return "0"
    s=format(value,"f")
    if "." in s:s=s.rstrip("0").rstrip(".")
    return s.replace(".",",")

def answer(calc):
    # Recheck bounds independently of parser; callers cannot pass arbitrary
    # operators or unbounded mathematical objects into the read-only evaluator.
    if type(calc) is not Calculation or calc.operator not in ("+","-","*","/"):
        raise ValueError("arithmetic intent")
    a,b=calc.left,calc.right
    if any(type(x) is not Decimal or not x.is_finite() or abs(x)>=Decimal("1000000000")
           or not -6<=x.as_tuple().exponent<=0 for x in (a,b)):
        raise ValueError("arithmetic operands")
    if calc.operator=="/" and b==0:return "На ноль делить нельзя."
    with localcontext() as ctx:
        ctx.prec=48
        if calc.operator=="+":result=a+b
        elif calc.operator=="-":result=a-b
        elif calc.operator=="*":result=a*b
        else:
            result=a/b
            rounded=result.quantize(Decimal("0.000000000001"),rounding=ROUND_HALF_EVEN)
            if rounded!=result:
                # Explicitly distinguish a rounded answer from an exact one.
                if not rounded and result:return "Результат по модулю меньше 0,000000000001."
                return "Приблизительно "+_fmt(rounded)+"."
            result=rounded
        return "Ответ: "+_fmt(result)+"."
