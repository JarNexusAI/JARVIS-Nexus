"""Убирает знаки препинания, которые распознавание добавляет в команды."""
import re

# Запятые и точки внутри чисел (2,5; 25.12), адресов (site.com) и времени (7:30) остаются.
_PUNCT = re.compile(r"(?<!\d),|,(?!\d)|[;!?…]|(?<!\d):|:(?!\d)|\.(?=\s|$)|(?<=\s)[—–-](?=\s)")
# Команды, после которых идёт диктуемый текст: его знаки препинания не трогаем.
_DICTATION = re.compile(r"^\W*(?:напиши|напишите|написать|отправь|отправить|напечатай|запомни|type|send)\b", re.I)
_HEAD_END = re.compile(r"\b(?:что|сообщение|текст)\b", re.I)


def _clean(s):
    return " ".join(_PUNCT.sub(" ", s).split())


def strip_punct(text):
    text = text.strip()
    verb = _DICTATION.match(text)
    if not verb:
        return _clean(text)
    end = _HEAD_END.search(text, verb.end())
    # «напиши, Саше, что …»: чистим только начало до слова «что»
    cut = end.end() if end and len(text[:end.end()].split()) <= 6 else verb.end()
    head, tail = _clean(text[:cut]), text[cut:].lstrip(" ,:;—–-")
    return (head + " " + tail).strip()
