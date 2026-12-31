"""Lightweight chat-language detector tuned for African communities.

No external models: keyword scoring for English, Nigerian Pidgin, Yoruba, Hausa, Igbo, Swahili,
French and Portuguese, plus script detection for Arabic and Amharic. Short or ambiguous
messages return None (not counted) to keep the stats honest.
"""
from __future__ import annotations

import re

LANG_NAMES = {
    "en": "English", "pcm": "Pidgin", "yo": "Yoruba", "ha": "Hausa", "ig": "Igbo", "sw": "Swahili",
    "fr": "French", "pt": "Portuguese", "ar": "Arabic", "am": "Amharic", "zu": "Zulu",
}

_WORDS = {
    "pcm": {"dey", "wetin", "abeg", "una", "oga", "sabi", "wahala", "dem", "comot", "pikin", "wey", "sef",
            "abi", "shey", "sha", "naim", "nawa", "chop", "oya", "jare", "gbam", "e don", "make we", "no be",
            "i go", "dey go", "na so", "how far", "wahala dey", "don", "kuku"},
    "yo": {"bawo", "jowo", "ekaro", "ekaaro", "ese", "ẹ", "mo", "ni", "omo", "oti", "kini", "ejo", "daadaa",
           "ore", "owo", "lo", "wa", "sebi", "abi", "oluwa", "ekule", "ekasan"},
    "ha": {"sannu", "nagode", "lafiya", "yaya", "wallahi", "kai", "ina", "zan", "kuma", "amma", "yanzu",
           "gaskiya", "kudi", "mutane", "dan", "nawa", "barka", "haka"},
    "ig": {"kedu", "biko", "nna", "ndewo", "daalu", "nwanne", "ego", "ihe", "maka", "gini", "onye", "nne",
           "chineke", "imela", "obi"},
    "sw": {"habari", "asante", "sana", "rafiki", "ndiyo", "hapana", "pesa", "nini", "karibu", "mambo",
           "poa", "sawa", "kwa", "na", "wewe", "mimi", "leo", "kesho"},
    "fr": {"bonjour", "merci", "je", "vous", "est", "les", "oui", "non", "pour", "avec", "pas", "comment",
           "salut", "mais", "une", "des", "c'est", "très"},
    "pt": {"obrigado", "obrigada", "você", "não", "sim", "olá", "bom", "dia", "como", "está", "muito", "para"},
    "zu": {"sawubona", "ngiyabonga", "yebo", "unjani", "ngiyaphila", "kahle"},
    "en": {"the", "is", "are", "and", "you", "what", "how", "when", "this", "that", "with", "have", "please",
           "thanks", "price", "market", "today", "why", "can", "will", "would", "about", "good", "morning"},
}
# words shared across languages carry less weight
_AMBIGUOUS = {"na", "wa", "lo", "ni", "ina", "dan", "abi", "kai", "obi", "nne", "don", "kwa", "dia", "bom"}

_ARABIC = re.compile(r"[؀-ۿ]")
_ETHIOPIC = re.compile(r"[ሀ-፿]")
_TOKEN = re.compile(r"[a-zà-ÿẹọṣ']+", re.I)


def detect(text: str) -> str | None:
    text = (text or "").strip()
    if len(text) < 6:
        return None
    if len(_ARABIC.findall(text)) >= 3:
        return "ar"
    if len(_ETHIOPIC.findall(text)) >= 3:
        return "am"
    low = text.lower()
    tokens = _TOKEN.findall(low)
    if len(tokens) < 2:
        return None
    joined = " " + " ".join(tokens) + " "
    scores: dict[str, float] = {}
    for lang, words in _WORDS.items():
        s = 0.0
        for w in words:
            if " " in w:
                if f" {w} " in joined:
                    s += 2
            elif w in tokens:
                s += 0.4 if w in _AMBIGUOUS else 1
        if s:
            scores[lang] = s
    if any(c in low for c in "ẹọṣ"):
        scores["yo"] = scores.get("yo", 0) + 2
    if not scores:
        return None
    best = max(scores, key=lambda k: scores[k])
    # Pidgin shares English vocabulary; any clear Pidgin marker wins over English
    if best == "en" and scores.get("pcm", 0) >= 1:
        best = "pcm"
    return best if scores[best] >= 1 else None
