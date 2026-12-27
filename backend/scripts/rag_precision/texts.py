"""Sentences of the generated precision corpus, in the six product languages.

Everything here is invented for the benchmark: no real company, person, or contract.
Each topic has a heading, a fact in two sentences (condition and amount) and a question
that is answered by both sentences together.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    heading: str
    fact: tuple[str, str]
    question: str


@dataclass(frozen=True)
class LanguageTexts:
    title: str
    in_document: str
    filler: tuple[str, ...]
    topics: tuple[Topic, ...]


PRODUCTS = ("Nordwind", "Calypso", "Meridian", "Tamarind", "Halcyon", "Quillon")

ENGLISH = LanguageTexts(
    title="{p} operations manual",
    in_document="{q} (operations manual {p})",
    filler=(
        "Every team lead reviews this section once a quarter and records the result.",
        "The rules apply to permanent staff, contractors, and temporary workers alike.",
        "Questions about this process go to the service desk, which answers within the day.",
        "Older versions of this page are kept in the archive and are no longer valid.",
        "A short training is offered to new colleagues during their first month.",
        "Exceptions are possible, but they need a written reason and a second signature.",
        "The checklist at the end of the chapter helps to avoid the most common mistakes.",
        "Local rules may be stricter than this manual, and then the local rules apply.",
        "Changes are announced in the monthly newsletter and on the notice board.",
        "Please keep a copy of the form, because auditors ask for it from time to time.",
    ),
    topics=(
        Topic(
            "Travel expenses",
            (
                "Hotel costs are refunded when the trip was approved in advance.",
                "The refund is limited to {n}.50 EUR per night, including breakfast.",
            ),
            "How much are hotel costs refunded per night and what is the condition?",
        ),
        Topic(
            "Annual leave",
            (
                "Unused vacation days can be moved to the next year if the manager agrees.",
                "They expire on 31 March, and at most {n} days can be moved.",
            ),
            "How many unused vacation days can be moved to the next year and when do they expire?",
        ),
        Topic(
            "Password rules",
            (
                "Accounts are locked after repeated failed sign-in attempts.",
                "The limit is {n} attempts, and the lock ends after 45 minutes.",
            ),
            "After how many failed sign-in attempts is an account locked and for how long?",
        ),
        Topic(
            "Machine maintenance",
            (
                "The hydraulic pump must be inspected by a certified technician.",
                "The inspection is due every {n} operating hours or twice a year.",
            ),
            "How often must the hydraulic pump be inspected and by whom?",
        ),
        Topic(
            "Data retention",
            (
                "Customer records are deleted after the contract has ended.",
                "Deletion happens after {n} months unless a legal hold is active.",
            ),
            "When are customer records deleted after the contract has ended?",
        ),
        Topic(
            "Emergency contact",
            (
                "In case of fire, leave the building first and then call the control room.",
                "The control room is reached at extension {n} at any time.",
            ),
            "Which extension reaches the control room in case of fire?",
        ),
    ),
)

GERMAN = LanguageTexts(
    title="{p} Betriebshandbuch",
    in_document="{q} (Betriebshandbuch {p})",
    filler=(
        "Jede Teamleitung prüft diesen Abschnitt einmal im Quartal und hält das Ergebnis fest.",
        "Die Regeln gelten für Festangestellte, Freiberufler und Aushilfen gleichermaßen.",
        "Fragen zu diesem Ablauf beantwortet der Servicedesk noch am selben Tag.",
        "Ältere Fassungen dieser Seite liegen im Archiv und sind nicht mehr gültig.",
        "Neue Kolleginnen und Kollegen erhalten im ersten Monat eine kurze Schulung.",
        "Ausnahmen sind möglich, brauchen aber eine Begründung und eine zweite Unterschrift.",
        "Die Checkliste am Ende des Kapitels hilft, die häufigsten Fehler zu vermeiden.",
        "Änderungen werden im monatlichen Rundbrief und am Schwarzen Brett bekannt gegeben.",
    ),
    topics=(
        Topic(
            "Reisekosten",
            (
                "Hotelkosten werden erstattet, wenn die Reise vorher genehmigt wurde.",
                "Die Erstattung ist auf {n},50 EUR pro Nacht begrenzt, z. B. inklusive Frühstück.",
            ),
            "Wie hoch ist die Erstattung der Hotelkosten pro Nacht und unter welcher Bedingung?",
        ),
        Topic(
            "Jahresurlaub",
            (
                "Nicht genommene Urlaubstage können ins nächste Jahr übertragen werden.",
                "Sie verfallen am 31. März, und höchstens {n} Tage sind übertragbar.",
            ),
            "Wie viele Urlaubstage können übertragen werden und wann verfallen sie?",
        ),
        Topic(
            "Maschinenwartung",
            (
                "Die Hydraulikpumpe muss von einer zertifizierten Fachkraft geprüft werden.",
                "Die Prüfung ist alle {n} Betriebsstunden oder zweimal im Jahr fällig.",
            ),
            "Wie oft muss die Hydraulikpumpe geprüft werden und von wem?",
        ),
        Topic(
            "Datenaufbewahrung",
            (
                "Kundendaten werden nach dem Ende des Vertrags gelöscht.",
                "Die Löschung erfolgt nach {n} Monaten, sofern keine Aufbewahrungspflicht besteht.",
            ),
            "Wann werden Kundendaten nach dem Ende des Vertrags gelöscht?",
        ),
    ),
)

SPANISH = LanguageTexts(
    title="{p} manual de operaciones",
    in_document="{q} (manual de operaciones {p})",
    filler=(
        "Cada responsable de equipo revisa esta sección una vez por trimestre.",
        "Las reglas se aplican al personal fijo, a los contratistas y a los temporales.",
        "Las preguntas sobre este proceso se envían a la mesa de servicio.",
        "Las versiones anteriores de esta página están en el archivo y ya no son válidas.",
        "Los nuevos compañeros reciben una breve formación durante el primer mes.",
        "Las excepciones son posibles, pero necesitan un motivo escrito y otra firma.",
        "Los cambios se anuncian en el boletín mensual y en el tablón de anuncios.",
    ),
    topics=(
        Topic(
            "Gastos de viaje",
            (
                "Los gastos de hotel se reembolsan cuando el viaje fue aprobado antes.",
                "El reembolso está limitado a {n},50 EUR por noche, desayuno incluido.",
            ),
            "¿Cuánto se reembolsa por noche de hotel y con qué condición?",
        ),
        Topic(
            "Vacaciones anuales",
            (
                "Los días de vacaciones no usados pueden pasar al año siguiente.",
                "Caducan el 31 de marzo y se pueden pasar como máximo {n} días.",
            ),
            "¿Cuántos días de vacaciones no usados pueden pasar al año siguiente y cuándo caducan?",
        ),
        Topic(
            "Mantenimiento de máquinas",
            (
                "La bomba hidráulica debe ser revisada por un técnico certificado.",
                "La revisión se hace cada {n} horas de servicio o dos veces al año.",
            ),
            "¿Cada cuánto se revisa la bomba hidráulica y quién lo hace?",
        ),
    ),
)

FRENCH = LanguageTexts(
    title="{p} manuel d'exploitation",
    in_document="{q} (manuel d'exploitation {p})",
    filler=(
        "Chaque responsable d'équipe relit cette section une fois par trimestre.",
        "Les règles s'appliquent aux salariés, aux prestataires et aux intérimaires.",
        "Les questions sur cette procédure sont adressées au centre de services.",
        "Les anciennes versions de cette page sont archivées et ne sont plus valables.",
        "Les nouveaux collègues suivent une courte formation pendant le premier mois.",
        "Des exceptions sont possibles, avec un motif écrit et une deuxième signature.",
        "Les changements sont annoncés dans la lettre mensuelle et sur le panneau d'affichage.",
    ),
    topics=(
        Topic(
            "Frais de déplacement",
            (
                "Les frais d'hôtel sont remboursés si le voyage a été approuvé à l'avance.",
                "Le remboursement est limité à {n},50 EUR par nuit, petit déjeuner compris.",
            ),
            "Quel est le remboursement par nuit d'hôtel et à quelle condition ?",
        ),
        Topic(
            "Congés annuels",
            (
                "Les jours de congé non pris peuvent être reportés à l'année suivante.",
                "Ils expirent le 31 mars, et {n} jours au maximum sont reportables.",
            ),
            "Combien de jours de congé non pris sont reportables et quand expirent-ils ?",
        ),
        Topic(
            "Entretien des machines",
            (
                "La pompe hydraulique doit être contrôlée par un technicien certifié.",
                "Le contrôle a lieu toutes les {n} heures de service ou deux fois par an.",
            ),
            "À quelle fréquence la pompe hydraulique est-elle contrôlée et par qui ?",
        ),
    ),
)

ARABIC = LanguageTexts(
    title="{p} دليل التشغيل",
    in_document="{q} (دليل التشغيل {p})",
    filler=(
        "يراجع كل قائد فريق هذا القسم مرة واحدة في كل ربع سنة ويسجل النتيجة.",
        "تنطبق القواعد على الموظفين الدائمين والمتعاقدين والعمال المؤقتين.",
        "ترسل الأسئلة حول هذا الإجراء إلى مكتب الخدمة الذي يجيب في اليوم نفسه.",
        "تحفظ النسخ القديمة من هذه الصفحة في الأرشيف ولم تعد صالحة.",
        "يحصل الزملاء الجدد على تدريب قصير خلال الشهر الأول.",
        "الاستثناءات ممكنة ولكنها تحتاج إلى سبب مكتوب وتوقيع ثان.",
        "تعلن التغييرات في النشرة الشهرية وعلى لوحة الإعلانات.",
    ),
    topics=(
        Topic(
            "نفقات السفر",
            (
                "تسترد تكاليف الفندق إذا تمت الموافقة على الرحلة مسبقا.",
                "الحد الأقصى للاسترداد هو {n}.50 يورو لليلة الواحدة مع الإفطار.",
            ),
            "كم يسترد من تكاليف الفندق لليلة الواحدة وما هو الشرط؟",
        ),
        Topic(
            "الإجازة السنوية",
            (
                "يمكن نقل أيام الإجازة غير المستخدمة إلى السنة التالية.",
                "تنتهي صلاحيتها في 31 مارس ويمكن نقل {n} أيام كحد أقصى.",
            ),
            "كم عدد أيام الإجازة التي يمكن نقلها إلى السنة التالية ومتى تنتهي؟",
        ),
        Topic(
            "صيانة الآلات",
            (
                "يجب أن يفحص المضخة الهيدروليكية فني معتمد.",
                "يتم الفحص كل {n} ساعة تشغيل أو مرتين في السنة.",
            ),
            "كم مرة يجب فحص المضخة الهيدروليكية ومن يقوم بذلك؟",
        ),
    ),
)

PERSIAN = LanguageTexts(
    title="{p} راهنمای بهره‌برداری",
    in_document="{q} (راهنمای بهره‌برداری {p})",
    filler=(
        "هر سرپرست تیم این بخش را هر سه ماه یک بار بررسی و نتیجه را ثبت می‌کند.",
        "این قواعد برای کارکنان دائم، پیمانکاران و نیروهای موقت یکسان است.",
        "پرسش‌های مربوط به این روند به میز خدمات فرستاده می‌شود.",
        "نسخه‌های قدیمی این صفحه در بایگانی نگهداری می‌شود و دیگر معتبر نیست.",
        "همکاران تازه در ماه اول یک آموزش کوتاه می‌بینند.",
        "استثنا ممکن است، اما به دلیل کتبی و امضای دوم نیاز دارد.",
        "تغییرات در خبرنامه ماهانه و روی تابلوی اعلانات اعلام می‌شود.",
    ),
    topics=(
        Topic(
            "هزینه‌های سفر",
            (
                "هزینه هتل در صورتی بازپرداخت می‌شود که سفر از پیش تأیید شده باشد.",
                "سقف بازپرداخت برای هر شب {n}.50 یورو با صبحانه است.",
            ),
            "برای هر شب هتل چقدر بازپرداخت می‌شود و شرط آن چیست؟",
        ),
        Topic(
            "مرخصی سالانه",
            (
                "روزهای مرخصی استفاده‌نشده را می‌توان به سال بعد منتقل کرد.",
                "این روزها در ۳۱ مارس باطل می‌شود و حداکثر {n} روز قابل انتقال است.",
            ),
            "چند روز مرخصی استفاده‌نشده به سال بعد منتقل می‌شود و کی باطل می‌شود؟",
        ),
        Topic(
            "نگهداری دستگاه‌ها",
            (
                "پمپ هیدرولیک باید توسط تکنسین دارای گواهی بازرسی شود.",
                "بازرسی هر {n} ساعت کارکرد یا دو بار در سال انجام می‌شود.",
            ),
            "پمپ هیدرولیک هر چند وقت یک بار و توسط چه کسی بازرسی می‌شود؟",
        ),
    ),
)

LANGUAGES: dict[str, LanguageTexts] = {
    "en": ENGLISH,
    "de": GERMAN,
    "es": SPANISH,
    "fr": FRENCH,
    "ar": ARABIC,
    "fa": PERSIAN,
}

# (heading, clause sentences, question): the answer is the whole clause.
CLAUSES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "Term and termination",
        (
            "Either party may terminate this agreement by written notice.",
            "The notice period is {n} days to the end of a calendar month.",
        ),
        "What is the notice period for terminating the agreement with {p}?",
    ),
    (
        "Fees and payment",
        (
            "The customer pays a monthly fee of EUR {n},450.75 plus value added tax.",
            "Invoices are due within 30 days, and late payments bear interest of 6.25 percent.",
        ),
        "What is the monthly fee in the {p} contract and when are invoices due?",
    ),
    (
        "Limitation of liability",
        (
            "The liability of the supplier is limited to direct damages.",
            "It does not exceed EUR {n},000,000.00 per contract year, except in case of intent.",
        ),
        "What is the liability cap per contract year in the {p} agreement?",
    ),
    (
        "Service levels",
        (
            "The supplier guarantees an availability of 99.{n} percent per month.",
            "If the availability is lower, the customer receives a credit of 5 percent of the fee.",
        ),
        "Which availability does {p} guarantee and what credit applies if it is missed?",
    ),
    (
        "Confidentiality",
        (
            "Each party keeps the confidential information of the other party secret.",
            "This duty continues for {n} years after the end of the agreement.",
        ),
        "How long does the confidentiality duty with {p} continue after the end of the agreement?",
    ),
)

SLIDES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "Revenue by region",
        ("Europe grew by {n} percent", "Asia stayed flat", "Two new sales offices opened"),
        "By how much did revenue in Europe grow in the {p} review?",
    ),
    (
        "Hiring plan",
        ("{n} open positions in engineering", "Interviews start in May", "Budget is approved"),
        "How many open engineering positions are in the {p} hiring plan?",
    ),
    (
        "Risks",
        ("Supplier delay of {n} weeks", "Currency changes", "Open audit finding"),
        "How long is the supplier delay in the {p} risks?",
    ),
)

THREADS: tuple[tuple[str, str, str], ...] = (
    (
        "Has anybody seen the error on the {p} billing page?",
        "Yes, it is error E-{n}, a restart of the invoice worker fixes it.",
        "How is the error on the {p} billing page fixed?",
    ),
    (
        "When does the {p} maintenance window start?",
        "It starts on Saturday at 22:{n} and takes three hours.",
        "When does the {p} maintenance window start and how long does it take?",
    ),
    (
        "Who approves access to the {p} data warehouse?",
        "Ticket OPS-{n} says the data office approves it within two days.",
        "Who approves access to the {p} data warehouse?",
    ),
)

SMALL_TALK: tuple[str, ...] = (
    "Good morning everybody, the coffee machine works again.",
    "Thanks, I will have a look after lunch.",
    "Can we move the meeting to the afternoon? I have a conflict.",
    "The build is green, I will merge the change now.",
    "Reminder: the team photo is tomorrow at noon.",
    "I am out of office on Friday, please ask the desk.",
)
