"""Reading the approved hours back from a returned review file. All values are fictional."""
from datetime import date, time, timedelta

import openpyxl
import pytest
from sample_export import COMPANY, Person, build_workbook, write_settings
from test_review_flow import Sheet, review_file

from punch_clock import settings
from punch_clock.approved_hours import read_approved_hours
from punch_clock.hours import week_hours
from punch_clock.jibble_export import UnsupportedExport
from punch_clock.reports import SOURCE_PREFIX, process_export
from punch_clock.review_workbook import (
    ADJUSTMENT, COMMENT, DATA_SHEET, EMPLOYEE, NOTES, OVERRIDE, OVERTIME, REGULAR, REVIEWED, TOTAL, WEEK_TOTAL,
)

MONDAY = date(2026, 3, 2)
TUESDAY, SATURDAY = MONDAY + timedelta(days=1), MONDAY + timedelta(days=5)


def shift(day, start="08:00:00", end="16:30:00"):
    return [(day, "In", start, ""), (day, "Out", end, "")]


def crew():
    return [
        # A long Monday, a normal Tuesday, and Saturday hours, which are all overtime.
        Person("Ann Painter", "AP-1", "Paint", shift(0, end="17:30:00") + shift(1) + shift(5, "07:30:00", "12:30:00")),
        # Forgot to clock out on Tuesday, so the supervisor types the hours.
        Person("Cal Painter", "CP-1", "Paint", shift(0) + [(1, "In", "08:00:00", "")]),
        Person("Dee Packer", "DP-1", "Packing", shift(2)),
    ]


@pytest.fixture
def result(tmp_path):
    weekend = {"Sat": {"start": "07:30", "end": "12:30"}}
    write_settings(
        settings.file_path(),
        {"Paint": "Bea Boss"},
        {"Paint": {"start": "08:00", "end": "16:30"}, "Packing": {"start": "08:00", "end": "16:30"}},
        weekend=weekend,
    )
    source = tmp_path / "export.xlsx"
    build_workbook(crew()).save(source)
    return process_export(source)


def test_an_untouched_file_gives_the_hours_worked_out_from_the_punches(result):
    path = review_file(result, "Bea Boss")
    approved = read_approved_hours(path)
    assert (approved.company, approved.start, approved.end, approved.group) == (COMPANY, MONDAY, MONDAY + timedelta(days=6), "Bea Boss")
    assert [(e.code, e.name, e.department) for e in approved.employees] == [
        ("AP-1", "Ann Painter", "Paint"),
        ("CP-1", "Cal Painter", "Paint"),
    ]
    exported = {e.code: e for e in result.export.employees}
    for employee in approved.employees:
        days = [exported[employee.code].days[d].hours for d in result.export.dates]
        for read, made in zip(employee.days, days):
            assert (read.total, read.regular, read.overtime) == (made.paid, made.regular, made.overtime)
        week = week_hours(days)
        assert (employee.regular, employee.overtime, employee.total) == (week.regular, week.overtime, week.paid)
    ann = approved.employees[0]
    assert ann.total == 480 + 540 + 300 - 30 * 0  # paid by the schedule: 9:00 Monday, 8:00 Tuesday, 5:00 Saturday
    assert ann.days[5].overtime == 300 and ann.days[5].regular == 0
    # Cal's Tuesday has no hours yet, and that is all that's wrong with the file.
    assert approved.employees[1].days_without_hours == (TUESDAY,)
    assert approved.employees[1].total is None
    assert approved.problems == ("Cal Painter, Tue Mar 3: the punches are incomplete and no hours were typed in Total approved hours.",)


def test_adjustments_typed_hours_and_comments_count(result):
    path = review_file(result, "Bea Boss")
    sheet = Sheet(path)
    sheet.set("Ann Painter", MONDAY, ADJUSTMENT, -60).set("Ann Painter", MONDAY, COMMENT, "Left early, not on Jibble")
    sheet.set("Ann Painter", MONDAY + timedelta(days=3), ADJUSTMENT, 300)  # forgot to punch on Thursday
    sheet.set("Cal Painter", TUESDAY, TOTAL, 7.5 / 24)  # typed as 7:30
    sheet.set("Ann Painter", WEEK_TOTAL, COMMENT, "OK")
    sheet.save()  # openpyxl keeps no formula results, like a program that doesn't recalculate

    approved = read_approved_hours(path)
    assert approved.problems == ()
    ann, cal = approved.employees
    monday, thursday = ann.days[0], ann.days[3]
    assert (monday.total, monday.adjustment, monday.overtime, monday.comment) == (480, -60, 0, "Left early, not on Jibble")
    assert (thursday.total, thursday.regular, thursday.overtime) == (300, 300, 0)
    assert ann.comment == "OK"
    assert ann.total == 480 + 480 + 300 + 300
    # Saturday's overtime first makes up the 2:30 the week is short of its scheduled 40:00, as in the file.
    assert (ann.regular, ann.overtime) == (1560, 0)
    tuesday = cal.days[1]
    assert (tuesday.total, tuesday.typed, cal.total) == (450, True, 480 + 450)


def as_format_1(path, reviewed=False):
    """Make the file as it was before the Week total override column: format 1 of the data sheet."""
    workbook = openpyxl.load_workbook(path)
    sheet = workbook["Review"]
    header = next(row[0].row for row in sheet.iter_rows() if row[0].value == EMPLOYEE)
    sheet.delete_cols(next(cell.column for cell in sheet[header] if cell.value == OVERRIDE))
    data = workbook[DATA_SHEET]
    next(r for r in data.iter_rows() if r[0].value == "Format")[1].value = 1
    later = next(cell.column for row in data.iter_rows() for cell in row if cell.value == "Scheduled minutes for a typed week total")
    data.delete_cols(later, 2)  # format 1 had neither this column nor Punches
    if reviewed:
        notes = next(cell.column for cell in sheet[header] if cell.value == NOTES)
        sheet.insert_cols(notes)
        sheet.cell(header, notes, REVIEWED)
    workbook.save(path)


def test_a_file_made_before_the_week_total_override_can_still_be_read(result):
    path = review_file(result, "Bea Boss")
    as_format_1(path)
    Sheet(path).set("Ann Painter", MONDAY, ADJUSTMENT, -60).save()
    approved = read_approved_hours(path)
    assert approved.problems == ("Cal Painter, Tue Mar 3: the punches are incomplete and no hours were typed in Total approved hours.",)
    assert approved.employees[0].total == 480 + 540 + 300 - 60
    assert approved.employees[0].override is None


def test_the_override_column_must_go_with_format_2_and_not_format_1(result):
    path = review_file(result, "Bea Boss")
    workbook = openpyxl.load_workbook(path)
    next(r for r in workbook[DATA_SHEET].iter_rows() if r[0].value == "Format")[1].value = 1
    workbook.save(path)
    with pytest.raises(UnsupportedExport, match="its column headings are different"):
        read_approved_hours(path)


def test_a_file_made_with_the_reviewed_column_can_still_be_read(result):
    """Review files made before Reviewed was dropped have it before Notes. Whatever it says is ignored."""
    path = review_file(result, "Bea Boss")
    as_format_1(path)
    workbook = openpyxl.load_workbook(path)
    sheet = workbook["Review"]
    header = next(row[0].row for row in sheet.iter_rows() if row[0].value == EMPLOYEE)
    notes = next(cell.column for cell in sheet[header] if cell.value == NOTES)
    sheet.insert_cols(notes)
    sheet.cell(header, notes, REVIEWED)
    workbook.save(path)
    Sheet(path).set("Ann Painter", WEEK_TOTAL, REVIEWED, "Yes").set("Ann Painter", MONDAY, ADJUSTMENT, -60).save()
    approved = read_approved_hours(path)
    assert approved.employees[0].total == 480 + 540 + 300 - 60


def test_every_problem_in_the_file_is_listed_at_once(result):
    path = review_file(result, "Bea Boss")
    sheet = Sheet(path)
    sheet.set("Ann Painter", MONDAY, ADJUSTMENT, 7)
    sheet.set("Ann Painter", TUESDAY, ADJUSTMENT, "half an hour")
    sheet.set("Ann Painter", MONDAY + timedelta(days=2), ADJUSTMENT, -15)  # no hours that day to take off
    sheet.set("Cal Painter", TUESDAY, TOTAL, 7 / 24 + 20 / 1440)  # 7:20
    sheet.set("Cal Painter", TUESDAY, ADJUSTMENT, 30)
    sheet.save()
    problems = read_approved_hours(path).problems
    assert problems == (
        "Ann Painter, Mon Mar 2: the adjustment, 7, isn't in steps of 15 minutes.",
        "Ann Painter, Tue Mar 3: the adjustment, half an hour, isn't a number of minutes.",
        "Ann Painter, Wed Mar 4: the adjustment, -15, would take the approved hours below zero.",
        "Cal Painter, Tue Mar 3: there's an adjustment, but the punches are incomplete, so type the total approved hours instead.",
        "Cal Painter, Tue Mar 3: the typed hours, 7:20, aren't a length of time in 15-minute steps, such as 7:30.",
    )


def test_typed_text_that_isnt_hours_is_listed(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Cal Painter", TUESDAY, TOTAL, "all day").save()
    assert read_approved_hours(path).problems == (
        'Cal Painter, Tue Mar 3: the typed hours, "all day", aren\'t a length of time in 15-minute steps, such as 7:30.',
    )


def test_a_locked_cell_typed_over_is_caught_rather_than_paid(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", TUESDAY, TOTAL, 10 / 24).save()
    approved = read_approved_hours(path)
    assert (
        "Ann Painter, Tue Mar 3: Total approved hours shows 10:00, but the adjustments, any week total override and the pay rules give 8:00. "
        "A locked cell may have been changed, or the file wasn't saved in Excel. Make changes with the Adjustment instead."
    ) in approved.problems
    assert approved.employees[0].days[1].total == 480  # the rules' figure is kept, never the typed-over one


def test_moved_or_renamed_rows_are_refused(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", TUESDAY, EMPLOYEE, "Someone Else - Paint").save()
    with pytest.raises(UnsupportedExport, match="the row for Ann Painter on Tue Mar 3 has moved"):
        read_approved_hours(path)


def test_files_that_arent_review_files_are_refused(result, tmp_path):
    with pytest.raises(UnsupportedExport, match="isn't a review file made by Punch Clock 0.11.0 or later"):
        read_approved_hours(result.folder / f"{SOURCE_PREFIX}{MONDAY}.xlsx")
    text = tmp_path / "notes.xlsx"
    text.write_text("not a workbook")
    with pytest.raises(UnsupportedExport, match="could not be opened"):
        read_approved_hours(text)


def test_a_file_from_an_older_version_without_the_data_sheet_is_refused(result):
    path = review_file(result, "Bea Boss")
    workbook = openpyxl.load_workbook(path)
    del workbook[DATA_SHEET]
    workbook.save(path)
    with pytest.raises(UnsupportedExport, match="isn't a review file made by Punch Clock 0.11.0 or later"):
        read_approved_hours(path)


def test_a_file_from_a_newer_version_asks_for_the_update(result):
    path = review_file(result, "Bea Boss")
    workbook = openpyxl.load_workbook(path)
    data = workbook[DATA_SHEET]
    row = next(r for r in data.iter_rows() if r[0].value == "Format")
    row[1].value = 99
    workbook.save(path)
    with pytest.raises(UnsupportedExport, match="made by a newer version of Punch Clock"):
        read_approved_hours(path)


def test_the_missing_supervisor_file_is_read_too(result):
    approved = read_approved_hours(review_file(result, "Missing supervisor"))
    assert approved.group == "Missing supervisor"
    assert [(e.code, e.total) for e in approved.employees] == [("DP-1", 480)]
    assert approved.problems == ()


def test_a_typed_week_total_replaces_the_days_hours(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 45).save()  # 45 hours on a scheduled week of 40
    approved = read_approved_hours(path)
    ann = approved.employees[0]
    assert (ann.override, ann.regular, ann.overtime, ann.total) == (2700, 2400, 300, 2700)
    assert ann.days[0].total == 540  # the days are still read, and still checked
    assert ann.days_total == 480 + 540 + 300  # beside what was typed, for the payroll summary
    assert approved.employees[1].override is None


@pytest.mark.parametrize("hours, expected", [(30, (1800, 0)), (42.25, (2400, 135)), (0, (0, 0)), (100, (2400, 3600))])
def test_a_typed_week_total_is_regular_up_to_the_scheduled_week_and_overtime_after(result, hours, expected):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, hours).save()
    ann = read_approved_hours(path).employees[0]
    assert ((ann.regular, ann.overtime), ann.total, ann.override) == (expected, round(hours * 60), round(hours * 60))


def test_a_typed_week_total_follows_a_schedule_longer_than_40_hours(tmp_path):
    """Nine-hour days, 45 hours a week: a typed 50 is 45 regular and 5 overtime."""
    write_settings(settings.file_path(), {"Paint": "Bea Boss"}, {"Paint": {"start": "08:00", "end": "17:30"}})
    source = tmp_path / "export.xlsx"
    build_workbook(crew()).save(source)
    path = review_file(process_export(source), "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 50).set("Cal Painter", WEEK_TOTAL, OVERRIDE, 44).save()
    ann, cal = read_approved_hours(path).employees
    assert (ann.regular, ann.overtime) == (45 * 60, 5 * 60)
    assert (cal.regular, cal.overtime) == (44 * 60, 0)


def test_a_typed_week_total_with_no_schedule_splits_at_40_hours(tmp_path):
    write_settings(settings.file_path(), {"Paint": "Bea Boss"})
    source = tmp_path / "export.xlsx"
    build_workbook(crew()).save(source)
    path = review_file(process_export(source), "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 42).save()
    ann = read_approved_hours(path).employees[0]
    assert (ann.regular, ann.overtime) == (40 * 60, 2 * 60)


def test_a_typed_week_total_stands_in_for_incomplete_punches(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Cal Painter", WEEK_TOTAL, OVERRIDE, 16).save()
    approved = read_approved_hours(path)
    cal = approved.employees[1]
    assert approved.problems == () and cal.problems == ()
    assert (cal.regular, cal.overtime, cal.total) == (960, 0, 960)
    assert cal.days_without_hours == (TUESDAY,) and cal.days[1].punched  # the day was worked, only its hours weren't typed


def test_a_day_with_no_source_row_is_not_counted_as_having_punches(result):
    path = review_file(result, "Bea Boss")
    approved = read_approved_hours(path)
    assert [day.punched for day in approved.employees[0].days] == [True, True, False, False, False, True, False]


def test_a_zero_week_total_is_a_typed_total(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 0).save()
    ann = read_approved_hours(path).employees[0]
    assert (ann.override, ann.regular, ann.overtime, ann.total) == (0, 0, 0, 0)


def test_a_cell_of_only_spaces_is_not_a_typed_week_total(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, "  ").save()
    approved = read_approved_hours(path)
    assert approved.employees[0].override is None and approved.employees[0].total == 480 + 540 + 300


@pytest.mark.parametrize(
    "typed, shown, reason",
    [
        (42.3, "42.3 hours", "isn't from 0 to 100 hours in steps of 0.25, such as 40 or 42.5"),
        (42.2501, "42.2501 hours", "isn't from 0 to 100 hours in steps of 0.25, such as 40 or 42.5"),
        (100.25, "100.25 hours", "isn't from 0 to 100 hours in steps of 0.25, such as 40 or 42.5"),
        (-1, "-1 hours", "isn't from 0 to 100 hours in steps of 0.25, such as 40 or 42.5"),
        ("lots", '"lots"', "is text, not a number of hours. Type it as a number, such as 42.5"),
        ("42", '"42"', "is text, not a number of hours. Type it as a number, such as 42.5"),
        (time(18, 0), "18:00", "is a time, not a number of hours. Type the hours as a number, such as 42.5, not as 42:30"),
    ],
)
def test_a_week_total_that_isnt_hours_in_quarter_hours_is_listed(result, typed, shown, reason):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, typed).save()
    approved = read_approved_hours(path)
    ann = approved.employees[0]
    assert len(ann.problems) == 1 and ann.problems[0] in approved.problems
    assert ann.problems[0] == f"Ann Painter, Week total: the week total override, {shown}, {reason}."
    assert (ann.regular, ann.overtime, ann.total, ann.override) == (None, None, None, None)


def test_mistakes_on_the_days_are_still_listed_under_a_typed_week_total(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 40).set("Ann Painter", MONDAY, ADJUSTMENT, 7).save()
    assert read_approved_hours(path).employees[0].problems == ("Ann Painter, Mon Mar 2: the adjustment, 7, isn't in steps of 15 minutes.",)


def test_a_week_figure_typed_over_is_still_caught_under_a_typed_week_total(result):
    path = review_file(result, "Bea Boss")
    Sheet(path).set("Ann Painter", WEEK_TOTAL, OVERRIDE, 40).set("Ann Painter", WEEK_TOTAL, REGULAR, 10 / 24).save()
    problems = read_approved_hours(path).employees[0].problems
    assert len(problems) == 1 and problems[0].startswith("Ann Painter, Week total: Regular hours shows 10:00, but")
    assert "week total override" in problems[0]
