"""Source texts of the generated benchmark pages (written for this repository)."""

from __future__ import annotations

EN = [
    "The maintenance team inspects every pump station twice a year. Each inspection covers "
    "the motor, the seals and the control cabinet, and the results are recorded on form 27-B.",
    "If the outlet pressure drops below 4.2 bar for more than 15 minutes, the duty engineer "
    "must be informed. The spare pump is started by hand until the cause has been found.",
    "Invoices above 12,500.00 EUR need two signatures. Orders placed after 30 November 2025 "
    "are booked in the next financial year and appear in the report of January 2026.",
]
DE = [
    "Die Wartung der Anlage erfolgt zweimal jährlich. Geprüft werden Motor, Dichtungen und "
    "Schaltschrank; die Ergebnisse müssen im Prüfbuch auf Seite 27 eingetragen werden.",
    "Fällt der Druck länger als 15 Minuten unter 4,2 bar, ist die Bereitschaft zu verständigen. "
    "Größere Schäden dürfen ausschließlich durch geschultes Personal behoben werden.",
]
FR = [
    "L'équipe de maintenance contrôle chaque station deux fois par an. Le contrôle comprend le "
    "moteur, les joints et l'armoire électrique; les résultats sont notés à la page 27.",
    "Si la pression reste inférieure à 4,2 bars pendant plus de 15 minutes, l'ingénieur "
    "d'astreinte doit être prévenu. La pompe de secours est alors démarrée à la main.",
]
ES = [
    "El equipo de mantenimiento revisa cada estación dos veces al año. La revisión incluye el "
    "motor, las juntas y el armario eléctrico; los resultados se anotan en la página 27.",
    "Si la presión baja de 4,2 bares durante más de 15 minutos, se avisará al técnico de "
    "guardia. ¿Quién arranca la bomba de reserva? Lo decide el jefe de turno en español.",
]
AR = [
    "يقوم فريق الصيانة بفحص كل محطة مرتين في السنة. يشمل الفحص المحرك والأختام وخزانة التحكم "
    "وتسجل النتائج في التقرير السنوي.",
    "إذا انخفض الضغط لفترة طويلة يجب إبلاغ المهندس المناوب فورا. يتم تشغيل المضخة الاحتياطية "
    "يدويا حتى يتم العثور على السبب.",
]
FA = [
    "گروه نگهداری هر ایستگاه را دو بار در سال بررسی می کند. این بررسی شامل موتور و تابلوی "
    "برق است و نتیجه در گزارش سالانه ثبت می شود.",
    "اگر فشار برای مدت طولانی کم شود باید مهندس کشیک را خبر کرد. پمپ یدکی تا پیدا شدن علت "
    "خرابی به صورت دستی روشن می شود.",
]
COLUMN_LEFT = [
    "Water leaves the reservoir through two parallel pipes. Both pipes can be closed "
    "separately, so repairs never interrupt the supply of the lower town.",
    "The older pipe was built in 1968 and is replaced in three steps until 2028.",
]
COLUMN_RIGHT = [
    "Electric power comes from the northern substation. A diesel generator takes over when "
    "the grid fails and can run for 36 hours without new fuel.",
    "Fuel is delivered every second Monday by the regional supplier.",
]
HEADER = "Regional Water Board - Annual Technical Report 2025 - Page 4 of 18"

TABLE = [
    ["Station", "Pumps", "Capacity", "Status"],
    ["Northfield", "4", "1,250", "Active"],
    ["Riverside", "3", "980", "Active"],
    ["Old Mill", "2", "415", "Closed"],
    ["Hilltop", "6", "2,310", "Active"],
    ["Eastgate", "5", "1,705", "Repair"],
]
# Merged header "2024" over two columns and "2025" over two; the truth repeats the merged
# text over its columns, so every value keeps its complete header.
MERGED_TOP = ["Region", "2024", "2025"]
MERGED = [
    ["Region", "2024 Plan", "2024 Actual", "2025 Plan", "2025 Actual"],
    ["North", "120", "118", "130", "127"],
    ["South", "95", "99", "101", "104"],
    ["West", "210", "188", "205", "199"],
    ["East", "64", "70", "72", "75"],
]
SPLIT_HEAD = ["Item", "Order no.", "Quantity", "Price"]
SPLIT_ROWS = [[f"Valve type {n}", f"A-{4100 + n * 7}", str(3 * n + 2), f"{n * 12}.50"]
              for n in range(1, 25)]  # fmt: skip

CHART_TITLE = "Water use by district"
CHART_X = "District"
CHART_Y = "Million litres"
CHART_BARS = [("North", 42), ("South", 35), ("West", 58), ("East", 27)]
CHART_LEGEND = "Year 2025"
CHART_CAPTION = "Figure 3: Yearly water use in the four districts."
CHART_LABELS = [
    CHART_TITLE, CHART_X, CHART_Y, CHART_LEGEND, CHART_CAPTION,
    *(name for name, _ in CHART_BARS), *(str(value) for _, value in CHART_BARS),
]  # fmt: skip
