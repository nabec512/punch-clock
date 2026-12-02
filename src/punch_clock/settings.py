"""Who supervises each department and the work schedules, from one file outside the app.

The file has a section for each organization, named as Jibble names it at the top of the
export, because two organizations can each have a department with the same name. An export
from an organization the file doesn't list is refused rather than given another one's settings.

These stay out of the app because the repository and its installers are public. Each PC
remembers where its file is, usually a shared drive, and otherwise looks in the home folder.
The file is read once each time reports are made, and never in the background, to leave the
drive alone. Each good read is copied to this PC, to fall back on if the file can't be reached.

The file is edited by hand, so anything in it the app doesn't recognise is refused rather than
ignored: a misspelled setting would otherwise quietly change someone's pay. Every PC reads the
same file, so it can also name the oldest version of the app allowed to use it.

Who pays each employee is in a second file, the accounting settings, kept where only accounting
can open it, as it holds everyone's payroll and employee numbers, and any cap on the hours the payroll pays. Department supervisors' PCs never
read it: the weekly reports don't need it. It says, for each employee, a payroll with their
employee number there, or a staffing agency. A contractor is paid through a payroll only up to
a weekly cap on their hours, and invoices the company for the rest, so their link also names the contractor company that
is billed for the hours over it. That follows the company on the books, not the organization they punch in, so each
employee is linked one by one. The payrolls and agencies are listed once at the top, so that a
misspelled one is caught instead of becoming a payroll of its own. Each agency is listed with the
company name and email its hours are sent to, and ``agency_pay`` holds the lunch charged per day
and the start of one two-week agency pay period. Each organization with agency staff says which
company sends those people's hours to the agency. It's never copied to a PC to fall back on: if it
can't be reached, the steps that need it stop.
"""
from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional

from punch_clock import __version__, version_numbers
from punch_clock.hours import BLOCK_MINUTES, DAY_NAMES, Schedule
from punch_clock.jibble_export import UnsupportedExport

FILE_NAME = "punch-clock-settings.json"
READ_TIMEOUT_SECONDS = 5  # a dropped network drive can otherwise hold the app up for a minute
WEEKDAYS = DAY_NAMES
DAY_LIST = "Mon, Tue, Wed, Thu, Fri, Sat or Sun"
MINIMUM_VERSION = "minimum_version"
PAYROLLS = "payrolls"
AGENCIES = "agencies"
CONTRACTORS = "contractors"
AGENCY_PAY = "agency_pay"
AGENCIES_PAID_BY = "agencies_paid_by"
PAYROLL_RUNS = "payroll_runs"
ACCOUNTING_FOLDER = "accounting_folder"
EMPLOYEES = "employees"
WEEKLY_HOURS_CAP = "weekly_hours_cap"  # in an employee's payroll link, in the accounting settings file only
CONTRACTOR = "contractor"  # in the same link, with the cap: who is billed for the hours over it
# What goes in the accounting settings file, and never in the shared one.
ACCOUNTING_SETTINGS = (PAYROLLS, AGENCIES, CONTRACTORS, AGENCY_PAY, PAYROLL_RUNS, ACCOUNTING_FOLDER)
ACCOUNTING_ORGANIZATION_SETTINGS = (EMPLOYEES, AGENCIES_PAID_BY)
PERIOD_DAYS = 14  # agency staff are paid every two weeks
ORGANIZATION_SECTIONS = ("supervisors", "department_schedules", "member_schedules")


@dataclass(frozen=True)
class PayLink:
    """Who pays an employee: a payroll, with their employee number there, or a staffing agency."""

    name: str  # as the payroll or agency knows them, which can differ from Jibble
    payroll: str = ""  # spelled as in the file's list of payrolls
    number: str = ""  # their employee number in that payroll, which is only unique within it
    agency: str = ""  # spelled as in the file's list of agencies
    # A contractor: paid through the payroll only up to ``cap`` minutes a week, all as regular hours. The hours over it are
    # billed to ``contractor``, spelled as in the file's list of contractors, instead. Both are set, or neither.
    cap: Optional[int] = None
    contractor: str = ""


@dataclass(frozen=True)
class Agency:
    name: str  # as listed in the settings file, and as each employee's link spells it
    legal_name: str  # the company the hours are sent to
    contact: str  # the email address the hours are sent to


@dataclass(frozen=True)
class AgencyPay:
    lunch_per_day: float  # dollars charged for each day with lunch
    period_starts: date  # the Monday one agency pay period starts; each lasts PERIOD_DAYS

    def period_of(self, day: date) -> date:
        """The Monday starting the pay period that ``day`` falls in."""
        return self.period_starts + timedelta(days=(day - self.period_starts).days // PERIOD_DAYS * PERIOD_DAYS)

    def period_before(self, day: date) -> date:
        """The Monday starting the latest pay period that has ended before ``day``."""
        return self.period_of(day) - timedelta(days=PERIOD_DAYS)

    def is_period_start(self, day: date) -> bool:
        return self.period_of(day) == day


@dataclass(frozen=True)
class Organization:
    name: str  # as written in the settings file
    supervisors: dict[str, str]  # a blank name means the department has none
    department_schedules: dict[str, Schedule]  # by _key of the department
    member_schedules: dict[str, Schedule]  # by _key of the member code; these override the department
    # The department each listed member is in, by _key of the member code, whatever their Jibble position says.
    # Spelled as in supervisors or department_schedules.
    member_departments: dict[str, str] = field(default_factory=dict)
    employees: dict[str, PayLink] = field(default_factory=dict)  # by _key of the member code
    agencies_paid_by: str = ""  # the company that sends this organization's agency staff hours to their agency

    def schedule_for(self, code: str, department: str) -> Optional[Schedule]:
        return self.member_schedules.get(_key(code)) or self.department_schedules.get(_key(department))

    def pay_link(self, code: str) -> Optional[PayLink]:
        return self.employees.get(_key(code))


@dataclass(frozen=True)
class Settings:
    organizations: dict[str, Organization]  # by organization_key
    path: Path  # the settings file, for messages
    note: str = ""  # set when these came from the copy on this PC
    payrolls: tuple[str, ...] = ()
    agencies: dict[str, Agency] = field(default_factory=dict)  # by name, as listed
    contractors: tuple[str, ...] = ()  # the companies billed for contractors' hours over their weekly caps
    agency_pay: Optional[AgencyPay] = None  # set whenever any agency is listed
    # Each payroll button's name, and the keys of the organizations whose files it reads, as organization_key gives
    # them. Empty for a single button that reads every organization.
    payroll_runs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Where returned files are kept and payroll and agency files are made, on a share only accounting can open.
    # None until it's set up, when each of those steps asks for a folder instead.
    accounting_folder: Optional[Path] = None
    accounting_path: Optional[Path] = None  # the accounting settings file these came from, if they did

    def payrolls_in(self, run: Optional[str]) -> tuple[str, ...]:
        """The payrolls that anyone in this run's organizations is paid through, or every payroll."""
        if run is None:
            return self.payrolls
        used = {
            link.payroll for key in self.payroll_runs[run] for link in self.organizations[key].employees.values() if link.payroll
        }
        return tuple(payroll for payroll in self.payrolls if payroll in used)

    @property
    def links_pay(self) -> bool:
        """Whether the file says who pays anyone yet. Until it does, nobody is reported as missing."""
        return any(organization.employees for organization in self.organizations.values())

    def organization(self, company: str) -> Organization:
        """The settings for the organization an export comes from, and never another one's."""
        if not company.strip():
            raise UnsupportedExport(
                "This file doesn't say which organization it's from, so Punch Clock can't tell whose "
                "supervisors and work schedules to use. Export it from Jibble again."
            )
        found = self.organizations.get(organization_key(company))
        if found is None:
            listed = ", ".join(o.name for o in self.organizations.values()) or "none yet"
            raise UnsupportedExport(
                f'This file is from {company}, but the settings file has no section for "{company}":'
                f"\n\n{self.path}\n\nAdd one under organizations, spelled as it is here, with its supervisors "
                f"and work schedules, then try again.\n\nOrganizations in the settings file: {listed}."
            )
        return found


class LayoutMistake(ValueError):
    """A mistake in the settings file, explained in words its editor can follow."""


class NeedsNewerApp(ValueError):
    """The settings file is meant for a newer version of the app than this one."""


def organization_key(name: str) -> str:
    """Capitals and extra spaces don't make a different organization."""
    return " ".join(name.split()).casefold()


def _key(name: str) -> str:
    """A space typed before or after a department or member code doesn't stop it matching."""
    return name.strip().casefold()


def _section(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        raise LayoutMistake(f"{where} should be a list of settings between curly brackets, {{ and }}.")
    return value


def _known(
    value: object, where: str, required: tuple[str, ...], optional: tuple[str, ...] = (), may_be_empty: bool = False
) -> dict:
    """A section with every setting it needs, and none the app doesn't know: a misspelled one mustn't be ignored."""
    section = _section(value, where)
    for name in required:
        if name not in section:
            hint = f' If there is nothing to put in it, write "{name}": {{}}' if may_be_empty else ""
            raise LayoutMistake(f'{where} needs "{name}".{hint}')
    allowed = (*required, *optional)
    for name in section:
        if name not in allowed:
            raise LayoutMistake(
                f'{where}: "{name}" isn\'t a setting Punch Clock knows, so check its spelling. '
                f"The settings that can go here are: {', '.join(allowed)}."
            )
    return section


def _app_data() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home()) / "Punch Clock"


def saved_copy_path() -> Path:
    return _app_data() / "saved-settings.json"


def location_path() -> Path:
    return _app_data() / "settings-location.txt"


def role_path() -> Path:
    """Which steps this PC's window shows. Only a convenience: what keeps pay data private is who can open the
    accounting settings file and folder."""
    return _app_data() / "role.txt"


def file_path() -> Path:
    """Where this PC was told the settings file is, or else the home folder."""
    try:
        chosen = location_path().read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        chosen = ""
    return Path(chosen) if chosen else Path.home() / FILE_NAME


def _time(text: object, where: str) -> time:
    try:
        value = datetime.strptime(text, "%H:%M").time()
    except (TypeError, ValueError):
        raise LayoutMistake(
            f"{where}: {json.dumps(text)} isn't a time. Write each time in quotes on the 24-hour clock, "
            'like "08:00" or "16:30".'
        ) from None
    if value.minute % BLOCK_MINUTES:
        raise LayoutMistake(
            f"{where}: {text} isn't on the quarter hour. Hours are paid in 15-minute blocks, "
            "so each start and end must be on :00, :15, :30 or :45."
        )
    return value


def _times(entry: dict, where: str) -> tuple[time, time]:
    start, end = _time(entry["start"], where), _time(entry["end"], where)
    if end <= start:
        raise LayoutMistake(f"{where}: the end, {entry['end']}, must be later than the start, {entry['start']}.")
    return start, end


def _days(listed: object, where: str) -> frozenset[int]:
    if not isinstance(listed, list) or not listed:
        raise LayoutMistake(
            f'{where}: days should list the days worked between square brackets, like ["Mon", "Tue"]. '
            "Leave days out for Monday to Friday."
        )
    for day in listed:
        if day not in WEEKDAYS:
            raise LayoutMistake(f"{where}: {json.dumps(day)} isn't a day. Use {DAY_LIST}.")
    return frozenset(WEEKDAYS.index(day) for day in listed)


def _weekend(entry: dict, where: str) -> dict[int, Schedule]:
    """Hours for days off, by day name. They have no lunch, and all of their hours are overtime."""
    hours = {}
    for day, times in _section(entry, where).items():
        if day not in WEEKDAYS:
            raise LayoutMistake(f'{where}: "{day}" isn\'t a day. Use {DAY_LIST}.')
        if not isinstance(times, dict) or set(times) != {"start", "end"}:
            raise LayoutMistake(f"{where}: the hours for {day} need a start and an end, and nothing else.")
        hours[WEEKDAYS.index(day)] = Schedule(*_times(times, f"{where}, {day}"), lunch=0)
    return hours


def _schedule(entry: dict, where: str, weekend: dict[int, Schedule]) -> Schedule:
    """``weekend`` is the organization's hours for days off, which this schedule can change day by day."""
    entry = _known(entry, where, ("start", "end"), ("days", "weekend"))
    start, end = _times(entry, where)
    days = _days(entry.get("days", WEEKDAYS[:5]), where)
    own = _weekend(entry.get("weekend", {}), f"{where}, weekend")
    schedule = Schedule(start, end, days, weekend=tuple(sorted({**weekend, **own}.items(), key=lambda item: item[0])))
    if schedule.full_minutes <= 0:
        raise LayoutMistake(
            f"{where}: {entry['start']} to {entry['end']} leaves no paid hours once the "
            f"{schedule.lunch}-minute lunch is taken off."
        )
    return schedule


def _no_repeats(pairs: list[tuple[str, object]]) -> dict:
    """JSON would quietly keep only the last of two sections with the same name."""
    seen: set[str] = set()
    for key, _ in pairs:
        if organization_key(key) in seen:
            raise LayoutMistake(f'"{key}" appears twice in the same place.')
        seen.add(organization_key(key))
    return dict(pairs)


def _organization(name: str, entry: object) -> Organization:
    moved = [setting for setting in ACCOUNTING_ORGANIZATION_SETTINGS if isinstance(entry, dict) and setting in entry]
    if moved:
        raise _belongs_in_accounting(f"{name}: {', '.join(moved)}")
    entry = _known(entry, name, ORGANIZATION_SECTIONS, ("weekend_schedule", "member_departments"), may_be_empty=True)
    supervisors = _section(entry["supervisors"], f"{name}, supervisors")
    if not all(isinstance(person, str) for person in supervisors.values()):
        raise LayoutMistake(f"{name}: each supervisor must be a name in quotes, or blank.")
    weekend = _weekend(entry.get("weekend_schedule", {}), f"{name}, weekend_schedule")
    departments = _section(entry["department_schedules"], f"{name}, department_schedules")
    members = _section(entry["member_schedules"], f"{name}, member_schedules")
    known = {_key(department): department.strip() for department in (*departments, *supervisors)}
    return Organization(
        name,
        {department.strip(): person for department, person in supervisors.items()},
        {_key(department): _schedule(hours, f"{name}, {department.strip()}", weekend) for department, hours in departments.items()},
        {_key(code): _schedule(hours, f"{name}, {code.strip()}", weekend) for code, hours in members.items()},
        _member_departments(entry.get("member_departments", {}), f"{name}, member_departments", known),
    )


def _belongs_in_accounting(what: str) -> LayoutMistake:
    return LayoutMistake(
        f"{what} belongs in the accounting settings file, not this one, as it's only for accounting to see. Move it "
        "there, under the same organization's name."
    )


def _pay_section(name: str, entry: object, payrolls: dict[str, str], agencies: dict[str, str], contractors: dict[str, str],
                 numbers: dict[tuple[str, int], tuple[str, str, Optional[int], str]]) -> tuple[dict[str, PayLink], str]:
    """An organization's section of the accounting settings file: who pays each member, and who sends agency hours."""
    entry = _known(entry, name, (), ACCOUNTING_ORGANIZATION_SETTINGS)
    employees = _pay_links(entry.get(EMPLOYEES, {}), f"{name}, {EMPLOYEES}", payrolls, agencies, contractors, numbers)
    paid_by = entry.get(AGENCIES_PAID_BY)
    if paid_by is not None and (not isinstance(paid_by, str) or not paid_by.strip()):
        raise LayoutMistake(f"{name}: {AGENCIES_PAID_BY} must be a company name in quotes.")
    if paid_by is None and any(link.agency for link in employees.values()):
        raise LayoutMistake(
            f'{name} has employees from an agency, so it needs "{AGENCIES_PAID_BY}": the name of the company that '
            "sends their hours to the agency, in quotes."
        )
    return employees, " ".join(paid_by.split()) if paid_by else ""


def _names(value: object, section: str) -> dict[str, str]:
    """The payrolls, agencies or contractors listed at the top of the file, by organization_key, spelled as listed."""
    if not isinstance(value, list) or not all(isinstance(name, str) and name.strip() for name in value):
        raise LayoutMistake(f'{section} should list names in quotes between square brackets, like ["First", "Second"].')
    names: dict[str, str] = {}
    for name in value:
        if organization_key(name) in names:
            raise LayoutMistake(f'{section}: "{name.strip()}" is listed twice.')
        names[organization_key(name)] = " ".join(name.split())
    return names


def _text_setting(entry: dict, setting: str, where: str, what: str) -> str:
    value = entry[setting]
    if not isinstance(value, str) or not value.strip():
        raise LayoutMistake(f"{where}: {setting} must be {what} in quotes.")
    return " ".join(value.split())


def _agencies(value: object) -> dict[str, Agency]:
    """The agencies listed at the top of the file, by organization_key, each with where its hours are sent."""
    agencies: dict[str, Agency] = {}
    if isinstance(value, list):
        raise LayoutMistake(
            f'{AGENCIES} needs each agency\'s legal_name and contact, like "{AGENCIES}": '
            '{ "Agency": { "legal_name": "Agency Inc.", "contact": "name@example.com" } }'
        )
    for name, entry in _section(value, AGENCIES).items():
        if not name.strip():
            raise LayoutMistake(f"{AGENCIES}: each agency needs a name.")
        where = f"{AGENCIES}, {name.strip()}"
        entry = _known(entry, where, ("legal_name", "contact"))
        legal_name = _text_setting(entry, "legal_name", where, "the company name their hours are sent to")
        contact = _text_setting(entry, "contact", where, "the email address their hours are sent to")
        user, _, domain = contact.partition("@")
        if " " in contact or not user or "." not in domain.strip("."):
            raise LayoutMistake(f'{where}: contact must be the email address their hours are sent to, like "name@example.com".')
        agencies[organization_key(name)] = Agency(" ".join(name.split()), legal_name, contact)
    return agencies


def _agency_pay(value: object) -> AgencyPay:
    entry = _known(value, AGENCY_PAY, ("lunch_per_day", "period_starts"))
    lunch = entry["lunch_per_day"]
    if (
        isinstance(lunch, bool) or not isinstance(lunch, (int, float))
        or lunch < 0 or abs(lunch * 100 - round(lunch * 100)) > 1e-6
    ):
        raise LayoutMistake(
            f"{AGENCY_PAY}: lunch_per_day must be the dollars charged for each day's lunch, as a number without "
            "quotes or a $ sign, like 3.00."
        )
    try:
        starts = date.fromisoformat(entry["period_starts"])
    except (TypeError, ValueError):
        starts = None
    if starts is None or starts.weekday() != 0:
        raise LayoutMistake(
            f"{AGENCY_PAY}: period_starts must be the Monday any agency pay period started, in quotes and written "
            'year-month-day, like "2026-03-02". Every period is two weeks, Monday to Sunday, counted from there.'
        )
    return AgencyPay(round(float(lunch), 2), starts)


def _listed(value: object, where: str, listed: dict[str, str], section: str) -> str:
    """A misspelled payroll or agency would otherwise start a file of its own, so it has to be in the list."""
    if isinstance(value, str) and organization_key(value) in listed:
        return listed[organization_key(value)]
    if not listed:
        raise LayoutMistake(
            f'{where}: {json.dumps(value)} needs to be listed in "{section}" at the top of the file, beside "organizations".'
        )
    raise LayoutMistake(
        f"{where}: {json.dumps(value)} isn't one of the {section} listed at the top of the file, so check its "
        f"spelling. Listed: {', '.join(listed.values())}."
    )


def _weekly_cap(value: object, where: str) -> int:
    """The most hours a week the payroll pays this person, in quarter hours, kept as minutes."""
    number = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    quarters = value * 60 / BLOCK_MINUTES if number else 0
    if round(quarters) < 1 or abs(quarters - round(quarters)) > 1e-6:
        raise LayoutMistake(
            f"{where}: {WEEKLY_HOURS_CAP} must be the most hours a week the payroll pays them, as a number without quotes, "
            "above 0 and in steps of 0.25, like 30 or 37.5."
        )
    return round(quarters) * BLOCK_MINUTES


def _employee_number(value: object, where: str) -> str:
    """Kept as written, as text, in case a payroll's numbers start with a zero."""
    text = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if not (text.isascii() and text.isdigit()):
        raise LayoutMistake(f'{where}: {json.dumps(value)} isn\'t an employee number. Write it in quotes, digits only, like "1234".')
    return text


def _pay_links(
    entry: object, where: str, payrolls: dict[str, str], agencies: dict[str, str], contractors: dict[str, str],
    numbers: dict[tuple[str, int], tuple[str, str, Optional[int], str]],
) -> dict[str, PayLink]:
    """Who pays each listed member. ``numbers`` holds the employee numbers given out so far in the whole file."""
    links = {}
    for code, link in _section(entry, where).items():
        here = f"{where}, {code.strip()}"
        link = _known(link, here, ("name",), ("payroll", "number", "agency", WEEKLY_HOURS_CAP, CONTRACTOR))
        if not isinstance(link["name"], str) or not link["name"].strip():
            raise LayoutMistake(f"{here}: name must be their name in quotes, as their payroll or agency knows them.")
        name = " ".join(link["name"].split())
        if "agency" in link:
            if WEEKLY_HOURS_CAP in link or CONTRACTOR in link:
                raise LayoutMistake(
                    f"{here}: {WEEKLY_HOURS_CAP} and {CONTRACTOR} are for someone paid through a payroll. "
                    "An agency is paid for all their hours."
                )
            if "payroll" in link or "number" in link:
                raise LayoutMistake(
                    f"{here}: someone is paid through a payroll or through an agency, not both. "
                    'Keep "payroll" and "number", or keep "agency".'
                )
            links[_key(code)] = PayLink(name, agency=_listed(link["agency"], f"{here}, agency", agencies, AGENCIES))
            continue
        if "payroll" not in link:
            raise LayoutMistake(f'{here} needs "payroll" and "number", or "agency" for someone an agency employs.')
        payroll = _listed(link["payroll"], f"{here}, payroll", payrolls, PAYROLLS)
        if "number" not in link:
            raise LayoutMistake(f'{here} needs "number", their employee number in {payroll}.')
        number = _employee_number(link["number"], here)
        # Two people with one number would have one person's hours paid to the other. One person can have two
        # member codes, though, after moving organization: the old one for the weeks before, the new one after.
        # So the same number is allowed under the same name, and the payroll files refuse it if both have hours.
        if (WEEKLY_HOURS_CAP in link) != (CONTRACTOR in link):
            missing, given = (CONTRACTOR, WEEKLY_HOURS_CAP) if WEEKLY_HOURS_CAP in link else (WEEKLY_HOURS_CAP, CONTRACTOR)
            raise LayoutMistake(
                f"{here}: {given} needs {missing} too. A contractor has a cap on the hours the payroll pays, and the "
                "company billed for the hours over it. Give both, or neither."
            )
        cap = _weekly_cap(link[WEEKLY_HOURS_CAP], here) if WEEKLY_HOURS_CAP in link else None
        contractor = _listed(link[CONTRACTOR], f"{here}, {CONTRACTOR}", contractors, CONTRACTORS) if CONTRACTOR in link else ""
        taken, owner, other_cap, other_contractor = numbers.setdefault((payroll, int(number)), (here, name, cap, contractor))
        if taken != here and organization_key(owner) != organization_key(name):
            raise LayoutMistake(
                f"Employee number {number} in {payroll} is given to both {taken} ({owner}) and {here} ({name}). "
                "Two people can't share a number. If it's one person who moved organization, give both the same name."
            )
        if taken != here and (other_cap, other_contractor) != (cap, contractor):
            raise LayoutMistake(
                f"{here} and {taken} are the same person in {payroll} (number {number}), so both need the same "
                f"{WEEKLY_HOURS_CAP} and {CONTRACTOR}, or neither."
            )
        links[_key(code)] = PayLink(name, payroll, number, cap=cap, contractor=contractor)
    return links


def _member_departments(entry: object, where: str, known: dict[str, str]) -> dict[str, str]:
    """For someone Jibble shows in the wrong position. A misspelled department would change their hours, so it's refused."""
    moved = {}
    for code, department in _section(entry, where).items():
        if not isinstance(department, str) or not department.strip():
            raise LayoutMistake(f"{where}: the department for {code.strip()} must be a department name in quotes.")
        if _key(department) not in known:
            raise LayoutMistake(
                f'{where}: "{department.strip()}" for {code.strip()} isn\'t one of the departments in supervisors '
                "or department_schedules, so check its spelling."
            )
        moved[_key(code)] = known[_key(department)]
    return moved


def _check_version(wanted: object) -> None:
    """Every PC reads the same file, and an older app would quietly leave out settings it doesn't know."""
    if wanted is None:
        return
    needed = version_numbers(wanted) if isinstance(wanted, str) else None
    if needed is None:
        raise LayoutMistake(f'{MINIMUM_VERSION} should be a version number in quotes, like "{__version__}".')
    running = version_numbers(__version__)
    if running and running < needed:
        raise NeedsNewerApp(".".join(str(number) for number in needed))


def _json(data: bytes) -> dict:
    """Accepts the byte order mark Notepad can add."""
    try:
        settings = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_no_repeats)
    except UnicodeDecodeError:
        raise LayoutMistake("It isn't saved as plain text. In Notepad, choose Save as, and set Encoding to UTF-8.") from None
    except json.JSONDecodeError as error:
        raise LayoutMistake(
            f"It can't be read as it's written. The problem is on line {error.lineno}, at or just before "
            f"character {error.colno}, or at the end of the line above. Look there for a missing or extra "
            "comma, quote mark or bracket. There's no comma after the last item in a list."
        ) from None
    if not isinstance(settings, dict):
        raise LayoutMistake("It should start with { and end with }.")
    # First, so that an older app asks to be updated instead of calling a newer setting a mistake.
    _check_version(settings.get(MINIMUM_VERSION))
    return settings


def _parse(data: bytes, path: Path, note: str = "") -> Settings:
    """The shared settings file: organizations, supervisors and schedules."""
    settings = _json(data)
    if "organizations" not in settings and "supervisors" in settings:
        raise LayoutMistake(
            "It's laid out the old way, for a single organization. Put each organization's supervisors, "
            "department_schedules and member_schedules in a section of its own under organizations."
        )
    moved = [setting for setting in ACCOUNTING_SETTINGS if setting in settings]
    if moved:
        raise _belongs_in_accounting(", ".join(moved))
    _known(settings, "The file", ("organizations",), (MINIMUM_VERSION,))
    sections = _section(settings["organizations"], "organizations")
    organizations = {organization_key(name): _organization(name, entry) for name, entry in sections.items()}
    return Settings(organizations, path, note)


def _parse_accounting(data: bytes, path: Path, shared: Settings) -> Settings:
    """The accounting settings file, added to the shared settings it goes with."""
    settings = _json(data)
    _known(settings, "The file", (), ("organizations", MINIMUM_VERSION, *ACCOUNTING_SETTINGS))
    payrolls = _names(settings.get(PAYROLLS, []), PAYROLLS)
    agency_list = _agencies(settings.get(AGENCIES, {}))
    agencies = {key: agency.name for key, agency in agency_list.items()}
    contractors = _names(settings.get(CONTRACTORS, []), CONTRACTORS)
    if agency_list and AGENCY_PAY not in settings:
        raise LayoutMistake(
            f'The file lists agencies, so it needs "{AGENCY_PAY}" beside them, with lunch_per_day and period_starts.'
        )
    agency_pay = _agency_pay(settings[AGENCY_PAY]) if AGENCY_PAY in settings else None
    numbers: dict[tuple[str, int], tuple[str, str, Optional[int], str]] = {}
    organizations = dict(shared.organizations)
    for name, entry in _section(settings.get("organizations", {}), "organizations").items():
        key = organization_key(name)
        if key not in organizations:
            listed = ", ".join(o.name for o in shared.organizations.values()) or "none"
            raise LayoutMistake(
                f'"{name.strip()}" isn\'t one of the organizations in the shared settings file, so check its spelling. '
                f"Organizations there: {listed}."
            )
        employees, paid_by = _pay_section(name, entry, payrolls, agencies, contractors, numbers)
        organizations[key] = replace(organizations[key], employees=employees, agencies_paid_by=paid_by)
    return replace(
        shared,
        organizations=organizations,
        payrolls=tuple(payrolls.values()),
        contractors=tuple(contractors.values()),
        agencies={a.name: a for a in agency_list.values()},
        agency_pay=agency_pay,
        payroll_runs=_payroll_runs(settings.get(PAYROLL_RUNS, {}), organizations),
        accounting_folder=_accounting_folder(settings.get(ACCOUNTING_FOLDER)),
        accounting_path=path,
    )


def _accounting_folder(value: object) -> Optional[Path]:
    if value is None:
        return None
    folder = Path(value.strip()) if isinstance(value, str) else None
    if folder is None or not folder.is_absolute():
        raise LayoutMistake(
            f"{ACCOUNTING_FOLDER} must be the full location of a folder, in quotes, with each \\ written twice, like "
            r'"\\\\server\\Accounting\\Punch Clock" or "D:\\Accounting\\Punch Clock".'
        )
    return folder


def _payroll_runs(value: object, organizations: dict[str, Organization]) -> dict[str, tuple[str, ...]]:
    """Each payroll button and its organizations. Every organization must be in exactly one, or its people would be
    paid twice or not at all."""
    runs: dict[str, tuple[str, ...]] = {}
    taken: dict[str, str] = {}
    for label, listed in _section(value, PAYROLL_RUNS).items():
        name = " ".join(label.split())
        where = f"{PAYROLL_RUNS}, {name}"
        if not name:
            raise LayoutMistake(f"{PAYROLL_RUNS}: each one needs a name, which goes on its button.")
        if not isinstance(listed, list) or not listed or not all(isinstance(item, str) for item in listed):
            raise LayoutMistake(f'{where} should list organizations in quotes between square brackets, like ["Example Co."].')
        keys = []
        for organization in listed:
            key = organization_key(organization)
            if key not in organizations:
                known = ", ".join(o.name for o in organizations.values())
                raise LayoutMistake(
                    f'{where}: "{organization.strip()}" isn\'t one of the organizations, so check its spelling. '
                    f"Organizations: {known}."
                )
            if key in taken:
                raise LayoutMistake(f"{where}: {organizations[key].name} is already in {taken[key]}. Put each organization in one.")
            taken[key] = name
            keys.append(key)
        runs[name] = tuple(keys)
    left = [organization.name for key, organization in organizations.items() if key not in taken]
    if runs and left:
        raise LayoutMistake(
            f"{PAYROLL_RUNS} leaves out {', '.join(left)}, so no payroll button would read its files. "
            "Add each organization to one of them."
        )
    return runs


def _checked(data: bytes, path: Path, parse=None, which: str = "settings file") -> Settings:
    try:
        return (parse or _parse)(data, path)
    except NeedsNewerApp as error:
        raise UnsupportedExport(
            f"The {which} needs Punch Clock {error} or newer, and this PC has {__version__}:\n\n{path}\n\n"
            "Close Punch Clock and open it again, and choose Yes when it offers to update. Then make the reports again. "
            "If it doesn't offer, install the latest version over this one."
        ) from error
    except LayoutMistake as error:
        raise UnsupportedExport(f"The {which} has a mistake in it:\n\n{path}\n\n{error}") from error
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise UnsupportedExport(f"The {which} has a mistake in it:\n\n{path}\n\nDetails: {error!r}") from error


def _read_file(path: Path) -> Optional[bytes]:
    """The file's contents, or None if they couldn't be had in time."""
    outcome: list[bytes] = []

    def read() -> None:
        try:
            outcome.append(path.read_bytes())
        except OSError:
            pass

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(READ_TIMEOUT_SECONDS)
    return outcome[0] if outcome else None


def _save_copy(data: bytes) -> None:
    """Not being able to save the copy shouldn't stop today's reports."""
    copy = saved_copy_path()
    pending = copy.with_suffix(".pending.json")
    try:
        copy.parent.mkdir(parents=True, exist_ok=True)
        pending.write_bytes(data)
        pending.replace(copy)
    except OSError:
        pending.unlink(missing_ok=True)


def _load_saved_copy(path: Path) -> Settings:
    copy = saved_copy_path()
    try:
        saved_on = date.fromtimestamp(copy.stat().st_mtime)
        return _parse(
            copy.read_bytes(),
            path,
            f"Used the settings saved on this PC on {saved_on}, because the settings file couldn't be reached.",
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise UnsupportedExport(
            "Punch Clock couldn't reach its settings file for the supervisors and work schedules:"
            f"\n\n{path}\n\nCheck that this PC is connected to the shared drive. "
            "If the file is somewhere else, choose Settings file... to show where it is."
        ) from error


def load() -> Settings:
    """A mistake in the file stops the run: the old copy may well be what it was meant to replace."""
    path = file_path()
    data = _read_file(path)
    if data is None:
        return _load_saved_copy(path)
    settings = _checked(data, path)
    _save_copy(data)
    return settings


def accounting_location_path() -> Path:
    return _app_data() / "accounting-settings-location.txt"


def accounting_file_path() -> Optional[Path]:
    """Where this PC was told the accounting settings file is. A department supervisor's PC has none."""
    try:
        chosen = accounting_location_path().read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        chosen = ""
    return Path(chosen) if chosen else None


ACCOUNTING_WHICH = "accounting settings file"


def _read_accounting(path: Path, shared: Settings) -> Settings:
    data = _read_file(path)
    if data is None:
        raise UnsupportedExport(
            f"The accounting settings file can't be reached:\n\n{path}\n\nCheck that this PC is connected to the "
            "accounting server, then try again."
        )
    return _checked(data, path, lambda data, path: _parse_accounting(data, path, shared), ACCOUNTING_WHICH)


def load_accounting(shared: Settings) -> Settings:
    """The shared settings with the accounting settings added, for the steps that pay people.

    Never from a copy kept on this PC: who is paid what stays on the accounting server.
    """
    path = accounting_file_path()
    if path is None:
        raise UnsupportedExport(
            "This PC hasn't been shown where the accounting settings file is. Choose Accounting settings file..., "
            "and pick it on the accounting server."
        )
    return _read_accounting(path, shared)


def load_full() -> Settings:
    """Both settings files, for receiving returned files and making payroll and agency files."""
    return load_accounting(load())


def use_accounting_file(path: Path) -> Settings:
    """Remember this accounting settings file for this PC, as long as it can be read and has no mistakes."""
    settings = _read_accounting(path, load())
    location = accounting_location_path()
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(str(path), encoding="utf-8")
    return settings


def split_settings(combined: dict) -> tuple[dict, dict]:
    """A settings file from before the split, as the shared and accounting files it becomes."""
    shared, accounting = {}, {}
    for key, value in combined.items():
        if key in ACCOUNTING_SETTINGS:
            accounting[key] = value
        elif key == "organizations" and isinstance(value, dict):
            shared["organizations"], pay = {}, {}
            for name, entry in value.items():
                entry = dict(entry) if isinstance(entry, dict) else entry
                moved = {k: entry.pop(k) for k in ACCOUNTING_ORGANIZATION_SETTINGS if isinstance(entry, dict) and k in entry}
                shared["organizations"][name] = entry
                if moved:
                    pay[name] = moved
            if pay:
                accounting["organizations"] = pay
        else:
            shared[key] = value
    if MINIMUM_VERSION in combined and accounting:
        accounting = {MINIMUM_VERSION: combined[MINIMUM_VERSION], **accounting}
    return shared, accounting


def use_file(path: Path) -> Settings:
    """Remember this file for this PC, as long as it can be read and has no mistakes."""
    data = _read_file(path)
    if data is None:
        raise UnsupportedExport(f"That settings file couldn't be opened:\n\n{path}")
    settings = _checked(data, path)
    location = location_path()
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(str(path), encoding="utf-8")
    _save_copy(data)  # so that a copy of the previous file can never stand in for this one
    return settings
