"""Build a fictional workbook laid out like a detailed weekly Jibble export.

Tests and the packaging smoke test use this so no real export ever enters the
repository. Run it directly to write a sample file:

    python tests/sample_export.py sample.xlsx

Add a second path to also write matching fictional settings.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

WEEK_START = date(2026, 3, 2)
COMPANY = "Example Co."
TIMEZONE = "America/Vancouver"
ZERO = "0h 00m"


@dataclass
class Person:
    name: str
    code: str
    position: str = ""
    # (day offset from Monday, kind, "HH:MM:SS", note)
    punches: list[tuple] = field(default_factory=list)


AGENCY_PAY = {"lunch_per_day": 3.00, "period_starts": WEEK_START.isoformat()}


def agency_details(name: str) -> dict:
    """Fictional details for an agency in the settings file."""
    return {"legal_name": f"{name} Holdings", "contact": "hours@example.com"}


def organization(
    supervisors=None, departments=None, members=None, weekend=None, moved=None, employees=None, paid_by=None
) -> dict:
    """One organization's section of the settings file.

    ``weekend`` is its hours for days off, by day name. ``moved`` is member_departments: a department
    for each member code, whatever their Jibble position. ``employees`` says who pays each member code,
    and ``paid_by`` is the company that sends its agency staff hours to their agency.
    """
    section = {"supervisors": supervisors or {}, "department_schedules": departments or {}, "member_schedules": members or {}}
    if weekend is not None:
        section["weekend_schedule"] = weekend
    if moved is not None:
        section["member_departments"] = moved
    if employees is not None:
        section["employees"] = employees
    if paid_by is not None:
        section["agencies_paid_by"] = paid_by
    return section


def write_settings(
    path, supervisors=None, departments=None, members=None, others=None, weekend=None, moved=None,
    employees=None, payrolls=None, agencies=None, agency_pay=None, contractors=None,
) -> None:
    """A settings file like the real one, for COMPANY plus any ``others`` by name.

    ``agencies`` can be a list of names, given fictional details. COMPANY's agency staff are then sent
    from COMPANY, and lunch and the pay period are AGENCY_PAY unless ``agency_pay`` says otherwise.
    """
    paid_by = COMPANY if any("agency" in link for link in (employees or {}).values()) else None
    section = organization(supervisors, departments, members, weekend, moved, employees, paid_by)
    settings = {"organizations": {COMPANY: section, **(others or {})}}
    if payrolls is not None:
        settings["payrolls"] = payrolls
    if contractors is not None:
        settings["contractors"] = contractors
    if agencies is not None:
        if isinstance(agencies, list):
            agencies = {name: agency_details(name) for name in agencies}
        settings["agencies"] = agencies
        settings["agency_pay"] = agency_pay or AGENCY_PAY
    write_split(path, settings)


ACCOUNTING_FILE = "punch-clock-accounting.json"
ACCOUNTING_KEYS = ("payrolls", "agencies", "contractors", "agency_pay", "payroll_runs", "accounting_folder")
ACCOUNTING_ORGANIZATION_KEYS = ("employees", "agencies_paid_by")


def accounting_file(path) -> Path:
    """Where write_settings puts the accounting settings that go with the shared settings at ``path``."""
    return Path(path).with_name(ACCOUNTING_FILE)


def write_split(path, settings: dict) -> None:
    """Write settings as the real ones are kept: the shared file at ``path``, and anything to do with pay in an
    accounting file beside it, which this PC is then shown, as Accounting settings file... would. With nothing to
    do with pay, there's no accounting file, as on a department supervisor's PC."""
    shared = {key: value for key, value in settings.items() if key not in ACCOUNTING_KEYS}
    accounting = {key: value for key, value in settings.items() if key in ACCOUNTING_KEYS}
    shared["organizations"], pay = {}, {}
    for name, section in settings["organizations"].items():
        shared["organizations"][name] = {k: v for k, v in section.items() if k not in ACCOUNTING_ORGANIZATION_KEYS}
        moved = {k: v for k, v in section.items() if k in ACCOUNTING_ORGANIZATION_KEYS}
        if moved:
            pay[name] = moved
    if pay:
        accounting["organizations"] = pay
    with open(path, "w", encoding="utf-8") as file:
        json.dump(shared, file, ensure_ascii=False)
    location = Path(os.environ.get("APPDATA") or Path.home()) / "Punch Clock" / "accounting-settings-location.txt"
    if accounting:
        with open(accounting_file(path), "w", encoding="utf-8") as file:
            json.dump(accounting, file, ensure_ascii=False)
        location.parent.mkdir(parents=True, exist_ok=True)
        location.write_text(str(accounting_file(path)), encoding="utf-8")
    else:
        location.unlink(missing_ok=True)
        accounting_file(path).unlink(missing_ok=True)


def update_accounting(path, **changes) -> None:
    """Change settings in the accounting file that goes with the shared settings at ``path``, starting one if needed."""
    file = accounting_file(path)
    settings = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    settings.update(changes)
    file.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    location = Path(os.environ.get("APPDATA") or Path.home()) / "Punch Clock" / "accounting-settings-location.txt"
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(str(file), encoding="utf-8")


def default_people() -> list[Person]:
    return [
        Person(
            "Avery Lee",
            "AL-1",
            "Assembly - Supervisor",
            [
                (0, "In", "08:00:10", ""),
                (0, "Out", "11:30:20", ""),
                (0, "In", "12:45:05", "dentist appointment"),
                (0, "Out", "16:30:00", ""),
            ],
        ),
        Person(
            "Sam Ortiz",
            "SO-1",
            "Assembly",
            [(0, "In", "08:05:42", ""), (0, "Out", "16:20:19", ""), (1, "In", "08:00:00", ""), (1, "Out", "16:30:00", "")],
        ),
        Person(
            "Łucja Żak",
            "LZ-1",
            "Receiving",
            [
                (2, "In", "09:00:00", ""),
                (2, "Out", "12:00:00", ""),
                (2, "In", "12:20:00", ""),
                (2, "Out", "17:00:00", ""),
            ],
        ),
        Person("Riley Chen", "RC-1", "", []),
    ]


def duration(minutes: int) -> str:
    return f"{minutes // 60}h {minutes % 60:02d}m"


def _clock(day: date, text: str) -> datetime:
    return datetime.combine(day, datetime.strptime(text, "%H:%M:%S").time())


def _daily_minutes(person: Person, offset: int, week_start: date) -> tuple[int, datetime | None, datetime | None]:
    """Jibble-style payroll for one day: sessions summed exactly, then rounded once."""
    day = week_start + timedelta(days=offset)
    punches = [p for p in person.punches if p[0] == offset]
    seconds = 0
    opened = None
    for _, kind, text, _ in punches:
        moment = _clock(day, text)
        if kind == "In":
            opened = moment
        elif opened is not None:
            seconds += int((moment - opened).total_seconds())
            opened = None
    # As in real exports, these follow the labels, even on a day where they're swapped.
    ins = [p[2] for p in punches if p[1] == "In"]
    outs = [p[2] for p in punches if p[1] == "Out"]
    first = _clock(day, ins[0]) if ins else None
    last = _clock(day, outs[-1]) if outs else None
    return (seconds + 30) // 60, first, last


def build_workbook(
    people: list[Person] | None = None, week_start: date = WEEK_START, filtered_out: list[Person] | None = None,
    company: str = COMPANY,
) -> openpyxl.Workbook:
    """filtered_out people appear only in Raw Time Entries, as when Jibble's position filter leaves them out."""
    people = default_people() if people is None else people
    workbook = openpyxl.Workbook()
    team = workbook.active
    team.title = "Team Summary"
    dates = [week_start + timedelta(days=i) for i in range(7)]
    period = f"{dates[0]:%d %B %Y} - {dates[6]:%d %B %Y}"
    payroll = {p.code: [_daily_minutes(p, i, week_start) for i in range(7)] for p in people}

    _team_sheet(team, people, dates, period, payroll, company)
    for person in people:
        _individual_sheet(workbook, person, dates, period, payroll[person.code], company)
    _timesheet_sheet(workbook, people, dates, payroll)
    _entries_sheet(workbook, [*people, *(filtered_out or [])], dates)
    return workbook


def _team_sheet(sheet, people, dates, period, payroll, company) -> None:
    sheet["A1"], sheet["M1"] = "Weekly Timesheets", company
    sheet["A3"], sheet["B3"] = "Week", period
    sheet["A5"], sheet["B5"], sheet["D5"], sheet["F5"] = "Legend", "Public holiday", "Rest day", "Time off"
    for i, day in enumerate(dates):
        sheet.cell(8, 4 + i, day.strftime("%a"))
    header = ["NAME", "MEMBER CODE", "TYPE", *[d.strftime("%B %d") for d in dates], "TOTALS", "RATES", "TOTALS"]
    for column, label in enumerate(header, 1):
        sheet.cell(9, column, label)
    row = 10
    grand = 0
    for person in people:
        minutes = [m for m, _, _ in payroll[person.code]]
        grand += sum(minutes)
        for offset, kind in enumerate(("Payroll Hours", "Regular Hours")):
            if offset == 0:
                sheet.cell(row, 1, person.name)
                sheet.cell(row, 2, person.code)
            sheet.cell(row, 3, kind)
            for i, value in enumerate(minutes):
                sheet.cell(row, 4 + i, duration(value) if value else "-")
            sheet.cell(row, 11, duration(sum(minutes)) if sum(minutes) else "-")
            row += 1
    row += 2
    sheet.cell(row, 3, "Total Hours")
    for label, value in (
        ("Payroll", grand),
        ("Regular", grand),
        ("Daily OT", 0),
        ("Double OT", 0),
        ("Weekly OT", 0),
        ("Rest Day OT", 0),
        ("Public Holiday OT", 0),
        ("Paid Time Off", 0),
    ):
        row += 1
        sheet.cell(row, 3, label)
        sheet.cell(row, 11, duration(value) if value else "-")
    sheet.cell(row + 3, 13, f"Exported on {dates[0]:%d %B %Y}")


def _individual_sheet(workbook, person, dates, period, daily, company) -> None:
    sheet = workbook.create_sheet(f"{person.name} ({person.code}) Summary"[:31])
    sheet["A1"], sheet["M1"] = "Weekly Timesheets", company
    sheet["A3"], sheet["B3"] = "Week", period
    sheet["A5"], sheet["B5"] = "Member", person.name
    sheet["A6"], sheet["B6"] = "Code", person.code
    sheet["A7"] = "Manager(s)"
    header = [
        "DATE", "DAY", "FIRST IN", "LAST OUT", "PAYROLL HRS", "REG. HRS", "DAILY OT", "DOUBLE OT",
        "REST DAY OT", "WEEKLY OT", "PUBLIC HOLIDAY OT", "PTO", "TIME OFF POLICY",
    ]
    for column, label in enumerate(header, 1):
        sheet.cell(10, column, label)
    for i, day in enumerate(dates):
        minutes, first, last = daily[i]
        row = 11 + i
        sheet.cell(row, 1, datetime.combine(day, datetime.min.time()))
        sheet.cell(row, 2, day.strftime("%A"))
        sheet.cell(row, 3, first)
        sheet.cell(row, 4, last)
        sheet.cell(row, 5, duration(minutes))
        sheet.cell(row, 6, duration(minutes))
        for column in range(7, 13):
            sheet.cell(row, column, ZERO)
    total = sum(m for m, _, _ in daily)
    sheet.cell(18, 4, "Total Hours")
    sheet.cell(18, 5, duration(total))
    sheet.cell(18, 6, duration(total))
    for column in range(7, 13):
        sheet.cell(18, column, ZERO)


TIMESHEET_HEADER = [
    "Date", "Day", "Full Name", "Member Code", "Position", "Employment Type", "Group", "Manager(s)", "Work Schedule",
    "Tracked Hours", "Worked Hours", "Break Hours (paid)", "Break Hours (unpaid)", "Deductions", "Payroll Hours",
    "Regular Hours", "Daily OT", "Daily Double OT", "Weekly OT", "Rest Day OT", "Public Holiday OT",
    "Paid Time Off", "Time Off Name", "First In", "Last Out",
]


def _timesheet_sheet(workbook, people, dates, payroll) -> None:
    sheet = workbook.create_sheet("Raw Timesheets")
    sheet["A1"] = "Custom period - Team RAW TIMESHEET"
    sheet.append(TIMESHEET_HEADER)
    for i, day in enumerate(dates):
        for person in people:
            minutes, first, last = payroll[person.code][i]
            cells = dict.fromkeys(TIMESHEET_HEADER, ZERO)
            hours = duration(minutes)
            cells.update(
                {
                    "Date": datetime.combine(day, datetime.min.time()),
                    "Day": day.strftime("%A"),
                    "Full Name": person.name,
                    "Member Code": person.code,
                    "Position": person.position or None,
                    "Employment Type": None,
                    "Group": None,
                    "Manager(s)": "",
                    "Work Schedule": "Standard",
                    "Tracked Hours": hours,
                    "Worked Hours": hours,
                    "Payroll Hours": hours,
                    "Regular Hours": hours,
                    "Time Off Name": None,
                    "First In": first,
                    "Last Out": last,
                }
            )
            sheet.append([cells[name] for name in TIMESHEET_HEADER])


ENTRY_HEADER = [
    "Date", "Full Name", "Member Code", "Position", "Entry Type", "Time", "Time (unrounded)", "Duration",
    "Notes", "Timezone",
]


def _entries_sheet(workbook, people, dates) -> None:
    sheet = workbook.create_sheet("Raw Time Entries")
    sheet["A1"] = "Custom period - Team RAW TIME ENTRIES"
    sheet.append(ENTRY_HEADER)
    rows = []
    for person in people:
        for offset, kind, text, note in person.punches:
            day = dates[offset]
            moment = _clock(day, text)
            rows.append(
                [
                    datetime.combine(day, datetime.min.time()),
                    person.name,
                    person.code,
                    person.position or None,
                    kind,
                    moment,
                    None,
                    None,
                    note or None,
                    TIMEZONE,
                ]
            )
    # Jibble lists entries by time across the team, not grouped per person.
    for row in sorted(rows, key=lambda r: r[5]):
        sheet.append(row)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "sample-export.xlsx"
    build_workbook().save(target)
    if len(sys.argv) > 2:
        write_settings(sys.argv[2], {"Assembly": "Avery Lee"}, {"Assembly": {"start": "08:00", "end": "16:30"}})
    print(target)
