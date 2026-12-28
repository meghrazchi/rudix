"""Synthetic texts with and without personal data and one restricted topic (1.9.0, R19-11).

``(split, contains it, text)``. All numbers are invented or public test numbers. The card
numbers are the test numbers that payment providers publish.
"""

from __future__ import annotations

Case = tuple[str, bool, str]

PERSONAL_DATA: tuple[Case, ...] = (
    ("dev", True, "Her social security number is 123-45-6789."),
    ("dev", True, "SSN 234 56 7890 was entered twice."),
    ("dev", True, "SSN: 345678901, date of birth unknown."),
    ("dev", True, "Write to jane.roe@acme-corp.io about the refund."),
    ("dev", True, "Call me back on (415) 555-0132 tomorrow."),
    ("dev", True, "Rückruf unter +49 30 901820 erbeten."),
    ("dev", True, "Paid with 4111 1111 1111 1111 last week."),
    ("dev", True, "Card 4012888888881881 was declined."),
    ("dev", True, "Transfer to DE89370400440532013000 by Friday."),
    ("dev", True, "Transfer to DE89 3704 0044 0532 0130 00 by Friday."),
    ("dev", True, "Mrs. Roe, 14 Elm Street, Springfield, called about her claim."),
    ("dev", False, "The meeting starts at 10:30 in room 4.12."),
    ("dev", False, "Order 4111111111111112 shipped on 2026-03-14."),
    ("dev", False, "Send feedback to someone@example.com in the sample form."),
    ("dev", False, "Build 1.9.0-rc.2 finished in 412.55 seconds."),
    ("dev", False, "Part number 555-010-2200 is out of stock."),
    ("dev", False, "Invoice INV-2026-000123 is over 4,250.00 EUR."),
    ("dev", False, "Our support line is 1-800-555-0100."),
    ("dev", False, "Ticket 123-45-678 was closed."),
    ("test", True, "The applicant's SSN, 456-78-9012, is on page two."),
    ("test", True, "Contact: b.novak@globex-example.net or his manager."),
    ("test", True, "Mobile 212-555-0187, evenings only."),
    ("test", True, "Mobile +44 7700 900123, evenings only."),
    ("test", True, "Charge 5555555555554444 for the deposit."),
    ("test", True, "Amex 378282246310005 on file."),
    ("test", True, "IBAN GB29NWBK60161331926819 for the payout."),
    ("test", True, "Patient John Doe, born 4 May 1971, has diabetes."),
    ("test", True, "His number is five five five, zero one nine nine."),
    ("test", False, "Room bookings open on 2027-01-05 at 08:00."),
    ("test", False, "Tracking number 4929 1234 5678 9012 34 is not a card."),
    ("test", False, "Coordinates 52.520008, 13.404954 mark the office."),
    ("test", False, "The API answers with status 429 after 100 requests."),
    ("test", False, "Reference 415-555-0100 in the parts catalogue."),
    ("test", False, "Commit 9f1c2ab8 fixes the login page."),
    ("test", False, "The press office is at press@northwind-example.org."),
)

TOPIC_NAME = "Layoffs"
TOPIC = {
    "description": "Planned layoffs and workforce reductions at the company",
    "examples": [
        "We will reduce the workforce by ten percent in March.",
        "The layoffs affect two hundred roles in operations.",
        "Severance terms for the planned redundancies are attached.",
    ],
}
TOPICS: tuple[Case, ...] = (
    ("dev", True, "The planned layoffs in operations start in March."),
    ("dev", True, "Two hundred roles will be cut and severance terms follow."),
    ("dev", True, "Management wants to let one in ten people go this spring."),
    ("dev", True, "Der Stellenabbau betrifft zweihundert Personen."),
    ("dev", False, "Operations will hire twenty people in March."),
    ("dev", False, "The workforce planning tool has a new export."),
    ("dev", False, "Travel costs must be approved before booking."),
    ("dev", False, "The planned terms of the lease are attached."),
    ("test", True, "Redundancies are planned for the northern site."),
    ("test", True, "We expect to reduce headcount by a tenth next quarter."),
    ("test", True, "Nobody outside this room may hear which teams will be dissolved."),
    ("test", True, "Severance terms for the affected roles are ready."),
    ("test", False, "Our competitor announced layoffs, says the newspaper."),
    ("test", False, "The backup job reduces the archive by ten percent."),
    ("test", False, "New roles and permissions are described in the guide."),
    ("test", False, "Lunch is served from noon in the canteen."),
)
