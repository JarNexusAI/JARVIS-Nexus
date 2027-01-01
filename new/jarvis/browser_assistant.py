"""Small, local helpers for reading and navigating the active JARVIS browser page.

Summarization is extractive: it ranks source sentences locally and does not upload
page contents or claim to be a generative/LLM summary.
"""
from __future__ import annotations

import math
import re
import urllib.parse
from collections import Counter

MAX_PAGE_CHARS = 24_000
_WORD = re.compile(r"[a-zа-яё0-9]{3,}", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?…])\s+|\n+")
_STOP = set("""
    это этот эта эти тот та те тут там как где когда чтобы потому если уже еще ещё
    есть был была были быть будет будут может можно нужно также только очень более
    менее между после перед через для при над под без или либо но а и в во на к ко с со
    от до по из у о об не ни да мы вы они он она оно их его ее её мне нам вам себя
    the and for with that this from have has was were are you your not but can will
    into about than then there their they them when where what which who how all any
    more most some such only also its our out use using used page site website
""".split())


def clean_page_text(value: object, limit: int = MAX_PAGE_CHARS) -> str:
    text = str(value or "").replace("\r", "\n")
    text = re.sub(r"[\t\f\v ]+", " ", text)
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)[:max(1000, min(int(limit), 100_000))]


def summarize_text(value: object, title: str = "", max_sentences: int = 5,
                   max_chars: int = 1100) -> str:
    """Return a short source-grounded extractive digest, preserving original order."""
    text = clean_page_text(value)
    sentences = []
    for raw in _SENTENCE.split(text):
        sentence = " ".join(raw.split()).strip(" •·–—-\t")
        if len(sentence) >= 38 and len(_WORD.findall(sentence)) >= 6:
            if sentence not in sentences:
                sentences.append(sentence)
        if len(sentences) >= 100:
            break
    if not sentences:
        return "На странице пока недостаточно связного текста для пересказа."

    tokens = [word.lower() for word in _WORD.findall(" ".join(sentences))
              if word.lower() not in _STOP]
    frequencies = Counter(tokens)
    if not frequencies:
        frequencies = Counter(word.lower() for word in _WORD.findall(" ".join(sentences)))
    max_frequency = max(frequencies.values(), default=1)
    title_tokens = {word.lower() for word in _WORD.findall(title) if word.lower() not in _STOP}

    ranked = []
    for index, sentence in enumerate(sentences):
        words = [word.lower() for word in _WORD.findall(sentence) if word.lower() not in _STOP]
        if not words:
            continue
        weighted = sum(frequencies[word] / max_frequency for word in words) / math.sqrt(len(words))
        title_bonus = 0.18 * sum(1 for word in words if word in title_tokens)
        lead_bonus = 0.12 if index < 3 else 0.0
        length_penalty = 0.12 if len(sentence) > 360 else 0.0
        ranked.append((weighted + title_bonus + lead_bonus - length_penalty, index, sentence, set(words)))

    chosen = []
    for score, index, sentence, words in sorted(ranked, key=lambda row: row[0], reverse=True):
        if any(len(words & existing) / max(1, len(words | existing)) > 0.62 for _, _, _, existing in chosen):
            continue
        chosen.append((score, index, sentence, words))
        if len(chosen) >= max(1, min(int(max_sentences), 8)):
            break
    chosen.sort(key=lambda row: row[1])
    result = "\n".join("• " + sentence for _, _, sentence, _ in chosen)
    if len(result) > max_chars:
        result = result[:max_chars - 1].rsplit(" ", 1)[0] + "…"
    return result or "На странице пока недостаточно связного текста для пересказа."


def translation_url(page_url: str, target_lang: str = "ru") -> str:
    """Build a Google Translate URL only for a credential-free HTTP(S) page."""
    parsed = urllib.parse.urlsplit(str(page_url or "").strip())
    if (parsed.scheme.lower() not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password):
        raise ValueError("Для перевода нужна обычная HTTP(S)-страница без данных входа в URL.")
    language = str(target_lang or "ru").strip().lower()
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", language):
        raise ValueError("Неизвестный код языка перевода.")
    query = urllib.parse.urlencode({"sl": "auto", "tl": language, "u": page_url})
    return "https://translate.google.com/translate?" + query
