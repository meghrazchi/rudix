"""Generated documents with hard questions: codes, near copies, replaced files, two files.

Every file of a family has the same words and differs only in a code, a name, or a number, as
invoices, error lists, and yearly policies do. ``build`` takes a ``Vocabulary``: the one below
was used while developing, the one in ``unseen.py`` only for the final numbers.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from uuid import NAMESPACE_URL, UUID, uuid5

from scripts.rag_precision.corpus import Doc, Page


@dataclass
class OrgDoc(Doc):
    """A document of one of the two organizations; ``deprecated`` ones were replaced."""

    org: int = 0
    deprecated: bool = False
    replaced_by: UUID | None = None

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"question-path:{self.org}:{self.filename}")


@dataclass(frozen=True)
class Asked:
    """``gold``: per needed passage the file and the words that must be in one chunk of it.
    No gold: nothing in the organization answers the question."""

    kind: str
    text: str
    gold: tuple[tuple[str, str], ...] = ()


@dataclass
class Corpus:
    docs: list[OrgDoc] = field(default_factory=list)
    questions: list[Asked] = field(default_factory=list)


@dataclass(frozen=True)
class Vocabulary:
    seed: int
    # Code list: file title, code pattern (``{n}``), sentence (``{code}``, ``{a}``, ``{b}``).
    list_title: str
    list_code: str
    list_line: str
    list_a: Sequence[str]
    list_b: Sequence[str]
    list_question: str
    # One small file per code.
    file_name: str
    file_code: str
    file_text: str
    file_parties: Sequence[str]
    file_question: str
    # The same topic in several languages: (title, text with {n}, question).
    topics: Sequence[tuple[str, str, str]]
    # Yearly versions of one policy per site: (title, text with {year} and {n}, question).
    policy: tuple[str, str, str]
    sites: Sequence[str]
    # Two files of one family compared: question with {x} and {y}.
    compare_question: str
    # Questions nothing answers; {code} is a code no document has.
    missing: Sequence[str]
    filler: Sequence[str]


DEVELOPMENT = Vocabulary(
    seed=11,
    list_title="Fault code reference {part}",
    list_code="E-{n}",
    list_line="{code}: The unit stops because {a}. Remedy: {b}, then restart the unit.",
    list_a=(
        "the inlet pressure is too low",
        "the cooling fan does not turn",
        "the door contact is open",
        "the oil temperature is too high",
        "the emergency circuit is interrupted",
        "the main drive draws too much current",
    ),
    list_b=(
        "clean the filter and check the hose",
        "replace the fuse F3",
        "close the cover and press reset",
        "wait twenty minutes and refill coolant",
        "call the service partner",
        "tighten the terminal screws",
        "calibrate the sensor again",
    ),
    list_question="What do I have to do when the display shows {code}?",
    file_name="invoice-{code}.pdf",
    file_code="INV-2026-{n:04d}",
    file_text=(
        "Invoice {code}\n\nBill to: {party}\n\nThank you for your order. The amount of {amount}.40 "
        "EUR is payable within {days} days without deduction. Please state the invoice number "
        "with your transfer. Goods stay our property until the invoice is paid in full."
    ),
    file_parties=("Arden Mills", "Bexley Foods", "Corvo Marine", "Delmar Optics", "Eastgate Labs"),
    file_question="What amount is payable for {code} and within how many days?",
    topics=(
        (
            "Remote work rules",
            "Employees may work from home up to {n} days per month after the trial period. The "
            "team lead confirms the days in the calendar.",
            "How many days per month may I work from home?",
        ),
        (
            "Regeln für Dienstwagen",
            "Der Dienstwagen darf privat bis {n} Kilometer im Monat genutzt werden. Darüber "
            "hinaus zahlt die Fahrerin oder der Fahrer die Kosten selbst.",
            "Wie viele Kilometer im Monat darf ich den Dienstwagen privat fahren?",
        ),
        (
            "Normas de formación",
            "Cada empleado dispone de {n} horas de formación al año pagadas por la empresa. Las "
            "horas no utilizadas no se acumulan.",
            "¿Cuántas horas de formación al año paga la empresa?",
        ),
        (
            "Règles de télétravail",
            "Le matériel informatique est remplacé tous les {n} mois. L'ancien appareil est rendu "
            "au service technique dans la semaine.",
            "Tous les combien de mois le matériel informatique est-il remplacé ?",
        ),
    ),
    policy=(
        "Travel policy {site} {year}",
        "Travel policy {site} {year}. The daily allowance for trips inside the country is {n} EUR. The "
        "allowance for trips abroad follows the country list. Receipts are handed in within "
        "thirty days after the trip.",
        "What is the daily allowance for trips inside the country in {site}?",
    ),
    sites=("Lyon", "Bergen", "Porto", "Graz", "Tartu"),
    compare_question="Compare the payment terms of {x} and {y}. Which one is due first?",
    missing=(
        "What do I have to do when the display shows {code}?",
        "How is the parental leave of contractors in Norway taxed?",
        "Which vaccine does the company doctor recommend for trips to Peru?",
    ),
    filler=(
        "The form is available from the front desk and on the internal pages.",
        "Please read the notes at the end of the document before you start.",
        "The responsible person is named in the appendix and changes every year.",
        "Deviations are recorded and discussed in the next monthly meeting.",
        "This section was reviewed by the quality team and is valid for all sites.",
        "Contact the help desk when something in this text is not clear.",
        "Copies on paper are not updated and may differ from this version.",
    ),
)


def _pages(blocks: list[str]) -> list[Page]:
    return [Page(1, "\n\n".join(blocks))]


def _paragraph(rng: random.Random, vocabulary: Vocabulary) -> str:
    return " ".join(rng.sample(list(vocabulary.filler), k=5))


def _code_lists(rng: random.Random, words: Vocabulary, corpus: Corpus) -> set[str]:
    numbers = rng.sample(range(1000, 9999), k=180)
    seen = {words.list_code.format(n=n) for n in numbers}
    for part in range(3):
        title = words.list_title.format(part=part + 1)
        name = title.replace(" ", "-") + ".pdf"
        lines = []
        for n in sorted(numbers[part * 60 : (part + 1) * 60]):
            code = words.list_code.format(n=n)
            line = words.list_line.format(
                code=code, a=rng.choice(words.list_a), b=rng.choice(words.list_b)
            )
            lines.append(line)
        corpus.docs.append(OrgDoc("codes", "en", name, "pdf", _pages([title, *lines])))
        for line in rng.sample(lines, k=6):
            question = words.list_question.format(code=line.split(":")[0])
            corpus.questions.append(Asked("code in a list", question, ((name, line),)))
    return seen


def _code_files(rng: random.Random, words: Vocabulary, corpus: Corpus) -> None:
    files: list[tuple[str, str, str]] = []
    for n in rng.sample(range(100, 999), k=40):
        code = words.file_code.format(n=n)
        amount, days = rng.randint(100, 9000), rng.choice((7, 10, 14, 21, 30, 45, 60))
        text = words.file_text.format(
            code=code, party=rng.choice(words.file_parties), amount=amount, days=days
        )
        name = words.file_name.format(code=code)
        corpus.docs.append(OrgDoc("file", "en", name, "pdf", _pages([text])))
        files.append((name, code, f"{amount}.40"))
        # The other organization has a file with the same code and other numbers.
        other = text.replace(f"{amount}.40", f"{amount + 1}.40")
        corpus.docs.append(OrgDoc("file", "en", name, "pdf", _pages([other]), org=1))
    for name, code, amount in rng.sample(files, k=12):
        question = words.file_question.format(code=code)
        corpus.questions.append(Asked("code of a file", question, ((name, amount),)))
    for _ in range(8):
        x, y = rng.sample(files, k=2)
        question = words.compare_question.format(x=x[1], y=y[1])
        gold = ((x[0], x[2]), (y[0], y[2]))
        corpus.questions.append(Asked("two files", question, gold))


def _topics(rng: random.Random, words: Vocabulary, corpus: Corpus) -> None:
    for title, text, question in words.topics:
        fact = text.format(n=rng.randint(11, 97))
        blocks = [title, *(_paragraph(rng, words) for _ in range(8))]
        blocks.insert(rng.randint(2, 7), fact)
        name = title.replace(" ", "-") + ".pdf"
        corpus.docs.append(OrgDoc("topic", "mixed", name, "pdf", _pages(blocks)))
        corpus.questions.append(Asked("plain question", question, ((name, fact),)))


def _policies(rng: random.Random, words: Vocabulary, corpus: Corpus) -> None:
    title, text, question = words.policy
    for number, site in enumerate(words.sites):
        versions: list[OrgDoc] = []
        amounts = rng.sample(range(20, 90), k=9)
        for year, amount in zip(range(2018, 2027), amounts, strict=True):
            fact = text.format(site=site, year=year, n=amount)
            name = title.format(site=site, year=year).replace(" ", "-") + ".pdf"
            # The current one is worded a little differently, so older ones are nearer.
            current = year == 2026
            blocks = [_paragraph(rng, words), fact] if current else [fact]
            versions.append(
                OrgDoc("policy", "en", name, "pdf", _pages(blocks), deprecated=not current)
            )
        if number % 2 == 0:
            # Every second site links each version to the next one; the others are only marked.
            for old, following in pairwise(versions):
                old.replaced_by = following.id
        corpus.docs += versions
        gold = ((name, fact),)
        corpus.questions.append(Asked("replaced files", question.format(site=site), gold))


def build(words: Vocabulary) -> Corpus:
    corpus = Corpus()
    rng = random.Random(words.seed)
    codes = _code_lists(rng, words, corpus)
    _code_files(rng, words, corpus)
    _topics(rng, words, corpus)
    _policies(rng, words, corpus)
    absent = next(
        code for n in range(1000, 9999) if (code := words.list_code.format(n=n)) not in codes
    )
    corpus.questions += [Asked("not found", q.format(code=absent)) for q in words.missing]
    return corpus
