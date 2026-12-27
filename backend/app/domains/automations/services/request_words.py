"""Does a sentence ask for something regular? (AU-09)

A word check in the six languages of the app, so that a normal question never costs a model
call. It may find too much (one small call more) or too little (the person still has the
button "Repeat this" and the gallery).
"""

from __future__ import annotations

import re

_PATTERNS = (
    # English
    r"\b(every|each) (other )?(day|morning|evening|week|weekday|month|quarter|mon|tues|wednes"
    r"|thurs|fri|satur|sun)\w*",
    r"\b(daily|weekly|monthly)\b",
    r"\b(tell|remind|notify|alert|warn|inform|message|email) me\b",
    r"\blet me know\b|\bkeep me (posted|updated|informed)\b|\bkeep an eye on\b",
    # German
    r"\bjede[nrsm]? (tag|morgen|woche|monat|quartal|werktag|montag|dienstag|mittwoch"
    r"|donnerstag|freitag|samstag|sonntag)\w*",
    r"\b(täglich|wöchentlich|monatlich|montags|dienstags|mittwochs|donnerstags|freitags)\b",
    r"\b(erinner\w*|benachrichtig\w*|informier\w*|warn\w*) mich\b"
    r"|\b(sag|sage|gib) mir (bescheid|wenn)\b",
    # French
    r"\b(chaque|tous les|toutes les) (jour|matin|semaine|mois|trimestre|lundi|mardi|mercredi"
    r"|jeudi|vendredi|samedi|dimanche)\w*",
    r"\b(hebdomadaire|quotidien|mensuel)\w*",
    r"\b(préviens|prévenez|avertis|avertissez|rappelle|rappelez|informe|informez)[- ]moi\b"
    r"|\b(dis|dites)[- ]moi (quand|si|lorsque)\b",
    # Spanish
    r"\b(cada|todos los|todas las) (día|mañana|semana|mes|trimestre|lunes|martes|miércoles"
    r"|jueves|viernes|sábado|domingo)\w*",
    r"\b(diariamente|semanalmente|mensualmente)\b",
    r"\b(avísame|recuérdame|notifícame|infórmame|adviérteme)\b|\bdime (cuando|cuándo|si)\b",
    # Persian
    r"هر (روز|هفته|ماه|صبح|دوشنبه|سه\s?شنبه|چهارشنبه|پنج\s?شنبه|جمعه|شنبه|یکشنبه)",
    r"(روزانه|هفتگی|ماهانه|ماهیانه)",
    r"(خبرم کن|به من خبر بده|بهم خبر بده|یادآوری کن|یادم بنداز|به من اطلاع بده|به من بگو وقتی)",
    # Arabic
    r"كل (يوم|أسبوع|شهر|صباح|اثنين|ثلاثاء|أربعاء|خميس|جمعة|سبت|أحد)",
    r"(يوميا|يوميًا|أسبوعيا|أسبوعيًا|شهريا|شهريًا)",
    r"(أخبرني (عندما|إذا|متى)|ذكرني|ذكّرني|نبهني|نبّهني|أبلغني|أعلمني)",
)
_REQUEST = re.compile("|".join(f"(?:{pattern})" for pattern in _PATTERNS), re.IGNORECASE)


def asks_for_automation(text: str) -> bool:
    words = text.replace(",", " ").replace("\u060c", " ").split()
    return _REQUEST.search(" ".join(words)) is not None
