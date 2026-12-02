"""Write the PDF of one contractor company's hours over the weekly caps, for one week, to check against its invoice.

Some employees are contractors: the payroll pays them only up to a weekly cap on their hours, and their company
bills the employer for the rest. This lists each person's hours over their cap. The hours are plain hours, with no
mention of overtime, and in decimals, like the payroll files. A PDF can't be edited, so it always agrees with the
payroll files made in the same run.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from reportlab.pdfgen import canvas

from punch_clock import __version__
from punch_clock.pdf_report import INK, LEFT, MUTED, PAGE_SIZE, RIGHT, RULE, WIDTH, _fonts, _para, _table, _write_note

if TYPE_CHECKING:
    from punch_clock.payroll_files import PayrollLine

HEADINGS = ("Employee", "Employee number", "Organization", "Hours over the weekly cap")
WIDTHS = (190, 80, 150, 120)
ROWS_PER_PAGE = 30


def hours_text(minutes: int) -> str:
    return f"{minutes / 60:.2f}"


def write_contractor_pdf(contractor: str, start: date, lines: "list[PayrollLine]", path: Path) -> None:
    """``lines`` are the people with hours over their cap, who this contractor company is billed for."""
    from punch_clock.returned_files import week_label

    regular, heavy = _fonts()
    pdf = canvas.Canvas(str(path), pagesize=PAGE_SIZE)
    pdf.setTitle(f"Contractor hours - {contractor} - {start:%Y-%m-%d}")
    pages = [lines[i : i + ROWS_PER_PAGE] for i in range(0, len(lines), ROWS_PER_PAGE)] or [[]]
    total = sum(line.over for line in lines)
    for number, chunk in enumerate(pages, 1):
        pdf.setFillColor(INK)
        pdf.setFont(heavy, 12)
        pdf.drawString(LEFT, 754, f"{contractor}: hours to bill")
        pdf.setFont(regular, 10)
        pdf.drawRightString(RIGHT, 754, week_label(start))
        pdf.setStrokeColor(RULE)
        pdf.line(LEFT, 742, RIGHT, 742)
        y = _write_note(
            pdf,
            "These are each person's hours over their weekly cap. They aren't paid through payroll. "
            "Hours are in decimals: 7.75 is 7 hours 45 minutes.",
            730,
            size=10,
        )
        rows = [HEADINGS, *((line.name, line.number, line.organization, hours_text(line.over)) for line in chunk)]
        if number == len(pages):
            rows.append((_para("Total", bold=True), "", "", _para(hours_text(total), bold=True)))
        table = _table(rows, WIDTHS)
        height = table.wrap(WIDTH, 700)[1]
        table.drawOn(pdf, LEFT, y - height)
        pdf.setFillColor(MUTED)
        pdf.setFont(regular, 8)
        pdf.drawString(LEFT, 34, f"Punch Clock {__version__}  |  {number} / {len(pages)}")
        pdf.showPage()
    pdf.save()
