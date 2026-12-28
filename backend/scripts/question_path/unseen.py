"""The vocabulary of the final numbers: another field, other code shapes, other languages.

Written before the changes and run only after them. Do not tune on it.
"""

from __future__ import annotations

from scripts.question_path.corpus import Vocabulary

UNSEEN = Vocabulary(
    seed=2027,
    list_title="Stock register hall {part}",
    list_code="QX{n}B",
    list_line="{code} is kept in {a}. Handling: {b}; report breakage on the same day.",
    list_a=(
        "the cold room behind gate four",
        "rack nineteen on the upper floor",
        "the locked cabinet next to the scales",
        "the outdoor shelter near the ramp",
        "the quarantine corner of the hall",
    ),
    list_b=(
        "wear gloves and lift with two people",
        "keep upright and away from light",
        "move only on a wooden pallet",
        "scan the label before and after",
        "do not stack more than three",
        "use the narrow forklift",
    ),
    list_question="Where do we store {code} and how is it handled?",
    file_name="{code} service report.docx",
    file_code="{n}/SR-88",
    file_text=(
        "Service report {code}\n\nCustomer: {party}\n\nThe technician checked the installation "
        "and exchanged the worn seals. The visit took {amount}.40 minutes in total and the next "
        "inspection is planned in {days} days. The customer signed the report on site and "
        "received a copy."
    ),
    file_parties=("Hollis Dairy", "Ivory Print", "Juniper Rail", "Kestrel Glass"),
    file_question="How long did the visit in report {code} take and when is the next inspection?",
    topics=(
        (
            "Visitor parking",
            "Guests park on level {n} of the garage and get a ticket at reception. The ticket is "
            "valid until midnight of the same day.",
            "On which level of the garage can my guests park?",
        ),
        (
            "Orario della mensa",
            "La mensa serve il pranzo fino alle quattordici e offre {n} posti a sedere. Le "
            "prenotazioni per gruppi si fanno il giorno prima.",
            "Quanti posti a sedere offre la mensa?",
        ),
        (
            "Afvalregels",
            "Batterijen worden elke {n} dagen opgehaald door een erkend bedrijf. Lege dozen gaan "
            "in de blauwe container naast de poort.",
            "Om de hoeveel dagen worden de batterijen opgehaald?",
        ),
        (
            "Schlüsselordnung",
            "Verlorene Schlüssel müssen innerhalb von {n} Stunden gemeldet werden. Die Kosten für "
            "ein neues Schloss trägt die Abteilung.",
            "Innerhalb welcher Zeit muss ich einen verlorenen Schlüssel melden?",
        ),
    ),
    policy=(
        "Bonus plan {site} {year}",
        "Bonus plan {site} {year}. The yearly bonus of the sales staff is {n} percent of the base "
        "salary when the target is reached. It is paid with the salary of March. Staff who leave "
        "before December get a share.",
        "How many percent of the base salary is the yearly bonus of the sales staff in {site}?",
    ),
    sites=("Turin", "Cork", "Malmo", "Brno", "Ghent"),
    compare_question="Which visit was longer, the one in {x} or the one in {y}?",
    missing=(
        "Where do we store {code} and how is it handled?",
        "What does the company pay for a gym membership in Lisbon?",
        "Who designed the logo of the staff football team?",
    ),
    filler=(
        "The register is checked by two people at the end of every quarter.",
        "Signs in the hall show the way and the emergency exits.",
        "Everyone who enters the hall has completed the safety course.",
        "The planning office answers questions between nine and four.",
        "Old labels are removed before a new one is attached.",
        "The list is printed once a month and hangs next to the entrance.",
        "Damaged goods are photographed before they are moved.",
    ),
)
