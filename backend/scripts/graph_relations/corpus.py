"""Generated documents with known relations for the relation benchmark.

One family per language and topic. Each holds versions uploaded out of order, a copy, a
contract with its amendment, a guide replaced by its own words, a ticket with a log file, a
thread that links a file, an invoice and an order with the same number, and near misses that
must not be related: two quarters of one report, equal file names in different folders, a
standard's number, and a common word that is also a file name. A second organization holds
documents with the same names. Everything is deterministic.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence
from dataclasses import dataclass, field

from scripts.graph_relations.texts import COMPANIES, PHRASES, TOPICS

FILLER_SENTENCES = 12


@dataclass
class Item:
    """The connector side of a document."""

    provider_id: str
    url: str
    kind: str = "cloud_file"
    parent: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class Doc:
    key: str
    filename: str
    text: str
    language: str
    org: int = 0
    uploader: int = 0
    item: Item | None = None
    copy_of: str | None = None


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    family: str
    # Every document needed for a complete answer; a copy counts for its original.
    gold: tuple[str, ...]
    # Documents whose value is out of date for this question.
    outdated: tuple[str, ...] = ()


@dataclass
class Corpus:
    docs: list[Doc]
    # relation kind -> directed pairs (from, to) of document keys
    truth: dict[str, set[tuple[str, str]]]
    questions: list[Question]


def _filler(rng: random.Random, phrases: dict[str, str], topic: str) -> str:
    days = rng.sample(range(200, 9000), FILLER_SENTENCES)
    return "\n\n".join(phrases["noise"].format(t=topic, n=day) for day in days)


def _paragraphs(*parts: str) -> str:
    return "\n\n".join(parts)


def _family(
    corpus: Corpus, language: str, topic: str, index: int, rng: random.Random, org: int
) -> None:
    p = PHRASES[language]
    fam = f"{org}-{language}-{index}"
    number = 100 + index
    company = f"{COMPANIES[index % len(COMPANIES)]} {language.upper()}{index}"
    value = rng.sample(range(11, 199), 12)
    docs, truth = corpus.docs, corpus.truth

    def add(key: str, filename: str, *text: str, **extra: object) -> str:
        name = f"{fam}:{key}"
        uploader = int(str(extra.pop("uploader", index % 3)))
        docs.append(Doc(name, filename, _paragraphs(*text), language, org, uploader, **extra))  # type: ignore[arg-type]
        return name

    def relate(kind: str, start: str, end: str) -> None:
        truth.setdefault(kind, set()).add((start, end))

    def fill() -> str:
        return _filler(rng, p, topic)

    # A policy in two versions, and a copy of the newer one.
    title = p["policy"].format(t=topic)
    body, tail = fill(), [p["scope"].format(t=topic), p["duty"].format(t=topic)]
    old = add("v1", f"{title} v1.pdf", title, p["limit"].format(t=topic, n=value[0]), *tail, body)
    current = (title, p["limit"].format(t=topic, n=value[1]), *tail, body)
    new = add("v2", f"{title} v2.pdf", *current)
    copy = add("copy", f"{title} v2 (1).pdf", *current, copy_of=new)
    relate("version", new, old)
    relate("duplicate", *sorted((copy, new)))
    corpus.questions += [
        Question("current value", p["limit_q"].format(t=topic), fam, (new,), (old,)),
        Question("old version", p["old_q"].format(t=topic), fam, (old,)),
    ]
    if org:
        return

    # A checklist that names the policy by its title: it means the current version.
    checklist = add(
        "checklist",
        f"{p['procedure'].format(t=topic)}.docx",
        p["steps"].format(t=topic),
        p["see"].format(x=title),
        fill(),
    )
    relate("reference", checklist, new)

    # A contract and its amendment.
    contract_title = p["contract"].format(c=company)
    contract = add(
        "contract",
        f"{contract_title}.pdf",
        contract_title,
        p["payment"].format(c=company, n=value[2]),
        p["liability"].format(c=company),
        fill(),
    )
    amendment = add(
        "amendment",
        f"{p['amendment'].format(c=company)}.pdf",
        p["amends"].format(x=contract_title),
        p["payment_new"].format(c=company, n=value[3]),
        fill(),
    )
    relate("amendment", amendment, contract)
    corpus.questions.append(
        Question("contract", p["payment_q"].format(c=company), fam, (amendment, contract))
    )

    # A guide replaced by a new one that says so; the names carry a year only.
    guide = p["guide"].format(t=topic)
    first = add("guide24", f"{guide} 2024.docx", p["contact"].format(t=topic, n=value[4]), fill())
    second = add(
        "guide25",
        f"{guide} 2025.docx",
        p["replaces"].format(x=f"{guide} 2024"),
        p["contact"].format(t=topic, n=value[5]),
        fill(),
    )
    relate("replacement", second, first)
    # A memo that names both in plain prose, without quotes.
    memo = add(
        "memo",
        f"memo-{language}{index}.docx",
        p["prose"].format(x=p["procedure"].format(t=topic), y=f"{guide} 2025"),
        "Customer service is open on Monday. Ask our customer service about lost keys.",
        fill(),
    )
    relate("prose reference", memo, checklist)
    relate("prose reference", memo, second)
    corpus.questions.append(
        Question("replaced guide", p["contact_q"].format(t=topic), fam, (second,), (first,))
    )

    # Two quarters of one report: related subjects, never versions of each other.
    report = p["report"].format(t=topic)
    shared = fill()
    for quarter, amount in (("Q1 2025", value[6]), ("Q2 2025", value[7])):
        text = p["total"].format(t=topic, x=quarter, n=amount * 100)
        key = add(quarter[:2], f"{report} {quarter}.pdf", text, shared)
        corpus.questions.append(
            Question("period", p["total_q"].format(t=topic, x=quarter), fam, (key,))
        )

    # A ticket with a log file and a link to the next ticket.
    prefix = f"OP{'ABCDEF'[list(TOPICS).index(language)]}"
    issue_key, next_key = f"{prefix}-{index + 1}", f"{prefix}-{(index + 1) % 4 + 1}"
    title = f"{issue_key}: {p['issue'].format(t=topic)}"
    issue = add(
        "issue",
        f"{title}.txt",
        title,
        p["issue_text"].format(t=topic),
        fill(),
        item=Item(
            f"issue-{issue_key}",
            f"https://jira.example.test/browse/{issue_key}",
            "issue",
            f"project-{prefix}",
            {"issue_key": issue_key, "links": [f"blocks {next_key}"]},
        ),
    )
    log = add(
        "log",
        f"gateway-{language}{index}.txt",
        p["log"].format(n=value[8] + 1000),
        *(f"0{n % 10}:1{n % 6} worker {n} heartbeat ok" for n in range(30)),
        item=Item(
            f"file-{issue_key}",
            f"https://jira.example.test/secure/attachment/{number}/log",
            "attachment",
            f"issue-{issue_key}",
        ),
    )
    relate("part of", log, issue)
    relate("ticket link", issue, f"{org}-{language}-{(index + 1) % 4}:issue")
    corpus.questions.append(Question("attachment", p["issue_q"].format(id=issue_key), fam, (log,)))

    # A chat thread that links a shared file and names the ticket.
    file_id = hashlib.sha256(fam.encode()).hexdigest()[:20]
    handbook = add(
        "handbook",
        f"form-seat-{language}{index}.docx",
        p["handbook"].format(n=value[9] + 5000),
        fill(),
        item=Item(f"drive-{file_id}", f"https://docs.example.test/document/d/{file_id}/edit"),
    )
    link = f"https://docs.example.test/document/d/{file_id}/view?usp=sharing"
    thread = add(
        "thread",
        f"general-{language}{index}.txt",
        p["thread"].format(t=topic, x=link, id=issue_key),
        fill(),
        item=Item(f"thread-{fam}", f"https://chat.example.test/{fam}", "thread", "channel-1"),
    )
    relate("reference", thread, handbook)
    relate("reference", thread, issue)
    corpus.questions.append(
        Question("linked file", p["thread_q"].format(t=topic), fam, (handbook,))
    )

    # An invoice and an order with the same number, in no file name.
    order_id = f"PO-{4000 + list(TOPICS).index(language) * 10 + index}"
    invoice = add(
        "invoice",
        f"scan-{language}{index}-a.pdf",
        p["invoice"].format(id=order_id, t=topic, n=value[10] * 10),
        fill(),
    )
    order = add(
        "order",
        f"scan-{language}{index}-b.pdf",
        p["order"].format(id=order_id, n=value[11]),
        fill(),
    )
    relate("same number", *sorted((invoice, order)))
    corpus.questions.append(
        Question("order", p["order_q"].format(id=order_id), fam, (invoice, order))
    )

    # Near misses: one file name in every folder, a standard's number, a common word. The
    # audit note also names two documents plainly, by exact title and by file name.
    add("readme", "README.txt", p["readme"].format(t=topic), fill())
    audit = add(
        "audit",
        f"audit-{language}{index}.txt",
        "The audit follows ISO-27001 and TLS-12. See Security requirements in the annex.",
        f"For the steps see \u201c{p['procedure'].format(t=topic)}\u201d; the output is in "
        f"gateway-{language}{index}.txt.",
        fill(),
    )
    relate("plain reference", audit, checklist)
    relate("plain reference", audit, log)


def build_corpus(seed: int = 7, languages: Sequence[str] = tuple(TOPICS)) -> Corpus:
    corpus = Corpus([], {}, [])
    rng = random.Random(seed)
    for language in languages:
        for index, topic in enumerate(TOPICS[language]):
            _family(corpus, language, topic, index, rng, 0)
    for language in languages[:2]:
        for index, topic in enumerate(TOPICS[language]):
            _family(corpus, language, topic, index, rng, 1)
    english = PHRASES["en"]
    corpus.docs += [
        Doc("0:security", "Security.pdf", _filler(rng, english, "Doors"), "en"),
        # The memos write "Customer service is open" and "our customer service".
        Doc("0:service", "Customer Service.pdf", _filler(rng, english, "Service"), "en"),
        Doc("0:iso", "ISO-27001 checklist.pdf", _filler(rng, english, "Audits"), "en"),
    ]
    rng.shuffle(corpus.docs)
    return corpus
