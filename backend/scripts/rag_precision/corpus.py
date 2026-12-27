"""Generated documents with questions whose answer span is known (deterministic).

A document is a list of pages as the extract and clean stages hand them to chunking: lines
wrapped as in a PDF, blank lines between blocks, page breaks inside paragraphs. A question
names the strings that must all be in one chunk for the answer to be complete.
"""

from __future__ import annotations

import random
import textwrap
from dataclasses import dataclass, field
from uuid import NAMESPACE_URL, UUID, uuid5

from scripts.rag_precision.texts import (
    CLAUSES,
    LANGUAGES,
    PRODUCTS,
    SLIDES,
    SMALL_TALK,
    THREADS,
    LanguageTexts,
)

LINES_PER_PAGE = 42
WIDTH = 92


@dataclass(frozen=True)
class Page:
    page_number: int
    text: str
    blocks: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Question:
    text: str
    answer: tuple[str, ...]


@dataclass
class Doc:
    kind: str
    language: str
    filename: str
    file_type: str
    pages: list[Page]
    questions: list[Question] = field(default_factory=list)
    ocr: bool = False

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"rag-precision:{self.filename}")


def _paginate(blocks: list[str], footer: str) -> list[Page]:
    """Wrap blocks and cut pages by line count, so a page break can hit a paragraph. Every
    page ends with the same footer and its number."""
    lines: list[str] = []
    for block in blocks:
        for raw in block.split("\n"):
            lines += textwrap.wrap(raw, WIDTH, break_long_words=False) or [""]
        lines.append("")
    pages = [lines[at : at + LINES_PER_PAGE] for at in range(0, len(lines), LINES_PER_PAGE)]
    return [
        Page(i, "\n".join(page).strip() + f"\n\n{footer} - {i} / {len(pages)}")
        for i, page in enumerate(pages, start=1)
    ]


def _paragraph(rng: random.Random, texts: LanguageTexts, count: int) -> list[str]:
    return rng.sample(texts.filler, k=min(count, len(texts.filler)))


def _manual(rng: random.Random, language: str, product: str) -> Doc:
    texts = LANGUAGES[language]
    blocks = [texts.title.format(p=product)]
    questions = []
    for number, topic in enumerate(texts.topics, start=1):
        blocks.append(f"{number}. {topic.heading}")
        value = rng.randint(11, 480)
        fact = [part.format(n=value) for part in topic.fact]
        body = [_paragraph(rng, texts, rng.randint(3, 6)) for _ in range(rng.randint(2, 4))]
        place = rng.randrange(len(body))
        at = rng.randrange(len(body[place]) + 1)
        body[place][at:at] = fact
        blocks += [" ".join(sentences) for sentences in body]
        questions.append(
            Question(texts.in_document.format(q=topic.question, p=product), tuple(fact))
        )
    name = texts.title.format(p=product).replace(" ", "-").replace("'", "-")
    return Doc("manual", language, f"{name}.pdf", "pdf", _paginate(blocks, product), questions)


def _contract(rng: random.Random, product: str) -> Doc:
    filler = LANGUAGES["en"].filler
    blocks = ["MASTER SERVICE AGREEMENT", f"between the customer and {product} Services Ltd."]
    questions = []
    for number, (heading, clause, question) in enumerate(CLAUSES, start=1):
        blocks.append(f"{number}. {heading}")
        value = rng.randint(11, 98)
        fact = tuple(part.format(n=value, p=product) for part in clause)
        position = rng.randint(1, 4)
        for sub in range(1, 6):
            text = " ".join(fact if sub == position else rng.sample(filler, k=rng.randint(2, 5)))
            blocks.append(f"{number}.{sub} {text}")
        questions.append(Question(question.format(p=product), fact))
    return Doc(
        "contract",
        "en",
        f"{product}-service-agreement.pdf",
        "pdf",
        _paginate(blocks, product),
        questions,
    )


def _table(rng: random.Random, product: str) -> Doc:
    header = ("Part number", "Description", "Unit price", "Stock", "Lead time")
    nouns = ("valve", "gasket", "bearing", "sensor", "filter", "motor", "relay", "cable")
    adjectives = ("steel", "brass", "rubber", "ceramic", "sealed", "compact", "heavy", "slim")
    rows = []
    for index in range(64):
        part = f"{product[:3].upper()}-{1000 + index * 7}"
        words = f"{adjectives[index % 8]} {nouns[(index // 8) % 8]}"
        price = f"{rng.randint(3, 900)}.{rng.randint(10, 99)} EUR"
        rows.append((part, words, price, str(rng.randint(0, 999)), f"{rng.randint(2, 60)} days"))
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    text = f"{product} price list\n\nPrices are net and valid until the end of the year.\n\n"
    picks = rng.sample(rows, k=6)
    questions = [
        Question(
            f"What is the unit price and lead time of the {row[1]} {row[0]}?",
            ("Unit price", "Lead time", row[0], row[2], row[4]),
        )
        for row in picks
    ]
    return Doc(
        "table",
        "en",
        f"{product}-price-list.pdf",
        "pdf",
        [Page(1, text + "\n".join(lines))],
        questions,
    )


def _hyphenate(rng: random.Random, text: str, width: int) -> list[str]:
    """Wrap like a scanned narrow column, splitting some long words at the line end."""
    lines, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 <= width:
            line = f"{line} {word}".strip()
            continue
        room = width - len(line) - 2
        if word.isalpha() and word.islower() and len(word) > 7 and 3 <= room < len(word) - 2:
            lines.append(f"{line} {word[:room]}-")
            line = word[room:]
        else:
            lines.append(line)
            line = word
    return [*lines, line]


def _scan(rng: random.Random, language: str, product: str) -> Doc:
    """An OCR page: narrow column, hyphenation, no blank lines, ligatures, stray marks."""
    source = _manual(rng, language, f"{product} scan")
    # Without the last block of each page: its footer.
    body = "\n\n".join(page.text.rsplit("\n\n", 1)[0] for page in source.pages)
    paragraphs = [" ".join(block.split("\n")) for block in body.split("\n\n")]
    lines: list[str] = []
    for paragraph in paragraphs:
        noisy = paragraph.replace("fi", "\ufb01") if rng.random() < 0.5 else paragraph
        lines += _hyphenate(rng, noisy, 58)
        if rng.random() < 0.2:
            lines.append(rng.choice(("~", "' .", "_ -")))
    pages = [lines[at : at + 50] for at in range(0, len(lines), 50)]
    source.pages = [Page(i, "\n".join(page)) for i, page in enumerate(pages, start=1)]
    source.kind, source.ocr = "ocr", True
    return source


def _slides(rng: random.Random, product: str) -> Doc:
    pages, questions = [], []
    for number, (title, bullets, question) in enumerate(SLIDES, start=1):
        value = rng.randint(11, 97)
        points = [bullet.format(n=value) for bullet in bullets]
        body = "\n".join(f"• {point}" for point in points)
        pages.append(Page(number, f"{title}\n\n{body}"))
        fact = next(p for p, raw in zip(points, bullets, strict=True) if "{n}" in raw)
        questions.append(Question(question.format(p=product), (title, fact)))
    return Doc("slides", "en", f"{product}-quarterly-review.pdf", "pdf", pages, questions)


def _thread(rng: random.Random, product: str) -> Doc:
    people = ("Ada", "Ben", "Chloe", "Dev", "Emil")
    lines, questions, minute = [], [], 0

    def say(text: str) -> None:
        nonlocal minute
        minute += rng.randint(1, 9)
        stamp = f"2026-03-{4 + minute // 600:02d} {8 + minute // 60 % 10:02d}:{minute % 60:02d}"
        lines.append(f"[{stamp}] {rng.choice(people)}: {text}")

    for asked, answered, question in THREADS:
        for _ in range(rng.randint(12, 22)):
            say(rng.choice(SMALL_TALK))
        value = rng.randint(11, 58)
        ask, answer = asked.format(p=product), answered.format(n=value)
        say(ask)
        say(answer)
        questions.append(Question(question.format(p=product), (ask, answer)))
    text = "\n".join(lines)
    return Doc("chat", "en", f"{product}-support-channel.txt", "txt", [Page(1, text)], questions)


def build_corpus(products: int = len(PRODUCTS), seed: int = 7) -> list[Doc]:
    """Every document kind for the first ``products`` invented products."""
    docs: list[Doc] = []
    for product in PRODUCTS[:products]:
        rng = random.Random(f"{seed}:{product}")
        docs += [_manual(rng, language, product) for language in LANGUAGES]
        docs += [_contract(rng, product), _table(rng, product), _slides(rng, product)]
        docs += [_scan(rng, "en", product), _scan(rng, "de", product), _thread(rng, product)]
    return docs
