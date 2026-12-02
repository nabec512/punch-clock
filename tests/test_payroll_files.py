"""Each payroll's PowerPay import file for one week, from the returned review files. All values are fictional."""
import re
import shutil
from datetime import date, timedelta

import openpyxl
import pytest
from pypdf import PdfReader
from sample_export import COMPANY, WEEK_START, Person, build_workbook, organization, update_accounting, write_settings
from test_review_flow import Sheet

from punch_clock import reports, settings
from punch_clock.app import dated_choices, payroll_button_names, payroll_summary
from punch_clock.jibble_export import UnsupportedExport
from punch_clock.payroll_files import last_full_week, make_payroll_files, plain_name, week_choices
from punch_clock.returned_files import week_label
from punch_clock.reports import REVIEW_FOLDER, process_export
from punch_clock.review_workbook import ADJUSTMENT, OVERRIDE, WEEK_TOTAL

NEXT_WEDNESDAY = WEEK_START + timedelta(days=9)
EIGHT_TO_FOUR_THIRTY = {"start": "08:00", "end": "16:30"}
FOLDER = "Payroll files 2026-03-02 to 2026-03-08"


def shift(day, start="08:00:00", end="16:30:00"):
    return [(day, "In", start, ""), (day, "Out", end, "")]


def weekdays():
    return [punch for day in range(5) for punch in shift(day)]


def crew():
    return [
        # A long Monday and Saturday hours, all overtime.
        Person("Eve Staff", "ES-1", "Paint", shift(0, end="17:30:00") + [p for d in range(1, 5) for p in shift(d)] + shift(5, "07:30:00", "12:30:00")),
        Person("Cy Staff", "CS-1", "Office", weekdays()),
        Person("Fay Staff", "FS-1", "Office", []),  # off all week
        Person("Ann Temp", "AT-1", "Packing", weekdays()),  # through an agency, and in a file of her own
    ]


EMPLOYEES = {
    "ES-1": {"name": "STAFF, EVE", "payroll": "Second Payroll", "number": "12"},
    "CS-1": {"name": "STAFF, CY", "payroll": "Main Payroll", "number": "7"},
    "FS-1": {"name": "STAFF, FAY", "payroll": "Main Payroll", "number": "3"},
    "AT-1": {"name": "TEMP, ANN", "agency": "Temp Staffing Inc."},
}


def setup_settings(employees=EMPLOYEES, others=None, contractors=("Bay Contracting",)):
    write_settings(
        settings.file_path(),
        {"Paint": "Bea Boss", "Office": "Ola Office"},
        {"Paint": EIGHT_TO_FOUR_THIRTY, "Packing": EIGHT_TO_FOUR_THIRTY, "Office": EIGHT_TO_FOUR_THIRTY},
        weekend={"Sat": {"start": "07:30", "end": "12:30"}},
        employees=employees,
        payrolls=["Main Payroll", "Second Payroll", "Third Payroll"],
        agencies=["Temp Staffing Inc."],
        contractors=list(contractors),
        others=others,
    )


@pytest.fixture
def returned(tmp_path):
    setup_settings()
    source = tmp_path / "export.xlsx"
    build_workbook(crew()).save(source)
    return tmp_path, process_export(source, tmp_path)


def review_file(result, part):
    return next(p for p in (result.folder / REVIEW_FOLDER).glob("*.xlsx") if part in p.name)


def read(path):
    return path.read_text(encoding="utf-8").splitlines()


def test_each_payroll_gets_its_peoples_regular_and_overtime_hours(returned):
    folder, _ = returned
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert result.start == WEEK_START and result.folder == folder / FOLDER
    assert sorted(p.name for p in result.folder.iterdir()) == [
        "Main Payroll 2026-03-02.csv", "Payroll summary 2026-03-02.txt", "Second Payroll 2026-03-02.csv",
    ]
    # Fay had no hours, so she isn't listed and nothing keyed for her is replaced. Ann is with an agency.
    header = "employee_name,employee_number,earning_code,hours,applicable_period"
    assert read(result.folder / "Main Payroll 2026-03-02.csv") == [header, "STAFF CY,7,RT,40.00,1"]
    # An hour on Monday and five on Saturday.
    assert read(result.folder / "Second Payroll 2026-03-02.csv") == [
        header, "STAFF EVE,12,RT,40.00,1", "STAFF EVE,12,OT,6.00,1",
    ]
    assert [(p.payroll, p.regular, p.overtime) for p in result.payrolls] == [("Main Payroll", 2400, 0), ("Second Payroll", 2400, 360)]
    assert "No one has hours this week in: Third Payroll, so there's no file for it." in result.warnings


def test_the_summary_lists_everyone_to_check_against_powerpay(returned):
    folder, _ = returned
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    text = result.summary.read_text(encoding="utf-8")
    assert "Payroll hours for Mon Mar 2 to Sun Mar 8, 2026" in text
    assert "Second Payroll: 1 person, 40.00 RT, 6.00 OT. File: Second Payroll 2026-03-02.csv" in text
    assert "12  STAFF, EVE" in text and "6.00 OT   Example Co." in text and "Reviewed" not in text
    assert "Third Payroll" in text  # under To check
    window = payroll_summary(result)
    assert "Main Payroll 2026-03-02.csv: 1 employee, 40.00 regular hours, 0.00 overtime" in window
    assert "Import each file into its payroll's run in PowerPay first" in window


def test_hours_come_from_what_the_supervisor_approved(returned):
    folder, week = returned
    sheet = Sheet(review_file(week, "Bea Boss"))
    sheet.set("Eve Staff", WEEK_START, ADJUSTMENT, -60).save()
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,40.00,1", "STAFF EVE,12,OT,5.00,1"]


def test_a_typed_week_total_is_paid_as_typed_and_listed_to_check_beside_the_days(returned):
    folder, week = returned
    Sheet(review_file(week, "Bea Boss")).set("Eve Staff", WEEK_TOTAL, OVERRIDE, 44).save()  # the days add up to 46
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,40.00,1", "STAFF EVE,12,OT,4.00,1"]
    check = [w for w in result.warnings if w.startswith("STAFF, EVE")]
    assert check == [
        "STAFF, EVE (Mon Mar 2 to Sun Mar 8, 2026): the supervisor typed 44.00 hours for the week instead of using the days' "
        "hours; the days add up to 46.00."
    ]
    assert "To check:" in result.summary.read_text(encoding="utf-8") and check[0] in result.summary.read_text(encoding="utf-8")


def test_a_typed_week_total_of_nothing_leaves_the_person_out_and_says_so(returned):
    folder, week = returned
    Sheet(review_file(week, "Bea Boss")).set("Eve Staff", WEEK_TOTAL, OVERRIDE, 0).save()
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert not (result.folder / "Second Payroll 2026-03-02.csv").exists()
    assert any("typed 0.00 hours" in w and "anything already keyed in PowerPay for them stays" in w for w in result.warnings)


def test_no_week_total_warning_without_a_typed_week_total(returned):
    folder, _ = returned
    assert not any("typed" in w for w in make_payroll_files(folder, today=NEXT_WEDNESDAY).warnings)


def test_someone_not_linked_stops_it(returned):
    folder, _ = returned
    setup_settings({code: link for code, link in EMPLOYEES.items() if code != "FS-1"})
    with pytest.raises(UnsupportedExport, match="doesn't say who pays these people") as stopped:
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert "Fay Staff (FS-1, Example Co.)" in str(stopped.value)
    assert not list(folder.glob("Payroll files*"))


def test_mistakes_in_a_file_with_payroll_staff_stop_it(returned):
    folder, week = returned
    Sheet(review_file(week, "Ola Office")).set("Cy Staff", WEEK_START, ADJUSTMENT, 7).save()
    with pytest.raises(UnsupportedExport, match="Cy Staff, Mon Mar 2: the adjustment, 7, isn't in steps of 15 minutes"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert not list(folder.glob("Payroll files*"))


def test_mistakes_in_a_file_of_agency_staff_only_dont_stop_it(returned):
    folder, week = returned
    Sheet(review_file(week, "Missing supervisor")).set("Ann Temp", WEEK_START, ADJUSTMENT, 7).save()
    assert len(make_payroll_files(folder, today=NEXT_WEDNESDAY).payrolls) == 2


def test_a_file_found_twice_is_refused(returned):
    folder, week = returned
    (folder / "Returned").mkdir()
    shutil.copy2(review_file(week, "Bea Boss"), folder / "Returned")
    with pytest.raises(UnsupportedExport, match="Bea Boss's file for the week of Mar 2 is in two files"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)


def test_an_organization_with_no_files_is_listed(returned):
    folder, _ = returned
    setup_settings(others={"Other Org": organization({"Paint": "Pia Other"}, {"Paint": EIGHT_TO_FOUR_THIRTY})})
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert "There are no files from Other Org for the week of Mar 2." in result.warnings


def test_only_the_last_full_week_is_read(returned):
    folder, _ = returned
    with pytest.raises(UnsupportedExport, match="no supervisor review files for Mon Mar 9 to Sun Mar 15, 2026"):
        make_payroll_files(folder, today=WEEK_START + timedelta(days=16))


def test_the_last_full_week_ends_on_the_sunday_before():
    assert last_full_week(date(2026, 11, 25)) == date(2026, 11, 16)  # a Wednesday
    assert last_full_week(date(2026, 11, 23)) == date(2026, 11, 16)  # the Monday after
    assert last_full_week(date(2026, 11, 22)) == date(2026, 11, 9)  # that Sunday, the week isn't over


def test_a_chosen_week_is_read_instead(returned):
    folder, _ = returned
    result = make_payroll_files(folder, today=WEEK_START + timedelta(days=30), start=WEEK_START)
    assert result.start == WEEK_START and len(result.payrolls) == 2
    assert not any("isn't over yet" in warning for warning in result.warnings)


def test_a_week_not_over_yet_can_be_made_with_a_warning(returned):
    folder, _ = returned
    result = make_payroll_files(folder, today=WEEK_START + timedelta(days=4), start=WEEK_START)
    assert result.warnings[0].startswith("Mon Mar 2 to Sun Mar 8, 2026 isn't over yet")
    assert "isn't over yet" in payroll_summary(result)
    assert "isn't over yet" in result.summary.read_text(encoding="utf-8")
    # On the Monday after, it's over.
    assert not any("isn't over" in w for w in make_payroll_files(folder, today=WEEK_START + timedelta(days=7), start=WEEK_START).warnings)


def test_a_chosen_week_must_start_on_a_monday_and_have_started(returned):
    folder, _ = returned
    with pytest.raises(UnsupportedExport, match="Tuesday Mar 3 isn't one"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY, start=WEEK_START + timedelta(days=1))
    with pytest.raises(UnsupportedExport, match="hasn't started yet"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY, start=WEEK_START + timedelta(days=14))


def test_the_weeks_to_choose_are_those_received_and_the_last_full_week():
    today = date(2026, 11, 27)  # a Friday
    received = {date(2026, 11, 23), date(2026, 11, 2), date(2026, 11, 30), date(2026, 11, 4)}
    # This week, received so far, and the last full week, which has nothing yet. A week yet to start, or a date that
    # isn't a Monday, isn't offered.
    assert week_choices(today, received) == [date(2026, 11, 23), date(2026, 11, 16), date(2026, 11, 2)]
    assert week_choices(today, set()) == [date(2026, 11, 16)]
    # When it can't be known, the recent weeks, this one first.
    recent = week_choices(today, None)
    assert recent[0] == date(2026, 11, 23) and recent[1] == date(2026, 11, 16) and len(recent) == 8


def test_the_week_list_says_which_isnt_over():
    today = date(2026, 11, 27)
    assert dated_choices(week_choices(today, {date(2026, 11, 23)}), week_label, 7, today) == [
        ("Mon Nov 23 to Sun Nov 29, 2026 (not over yet)", date(2026, 11, 23)),
        ("Mon Nov 16 to Sun Nov 22, 2026", date(2026, 11, 16)),
    ]


def test_making_them_again_makes_a_new_folder(returned):
    folder, _ = returned
    first = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert make_payroll_files(folder, today=NEXT_WEDNESDAY).folder == first.folder.with_name(FOLDER + " (2)")


def test_settings_without_payrolls_are_refused(returned):
    folder, _ = returned
    write_settings(settings.file_path(), {"Paint": "Bea Boss"})
    update_accounting(settings.file_path())  # an accounting settings file with nothing in it yet
    with pytest.raises(UnsupportedExport, match="doesn't list any payrolls yet"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)


def test_the_company_is_named_in_each_unlinked_line(returned):
    folder, _ = returned
    setup_settings({code: link for code, link in EMPLOYEES.items() if code not in ("FS-1", "CS-1")})
    with pytest.raises(UnsupportedExport) as stopped:
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert str(stopped.value).count(COMPANY) == 2


def test_a_missing_supervisor_file_is_listed(returned):
    folder, week = returned
    review_file(week, "Ola Office").unlink()
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert (
        "No file from Ola Office (Example Co.) for the week of Mar 2. If they had people that week, their hours are missing."
    ) in result.warnings


@pytest.mark.parametrize(
    "name, content",
    [
        ("Example Co. - Ola Office - Office - 2026-03-02 (returned).xlsx", b"locked with a password"),
        ("Example Co. - Ola Office - Office - 2026-03-02.xls", b"old format"),
    ],
)
def test_a_file_from_the_week_that_cant_be_read_stops_it(returned, name, content):
    folder, _ = returned
    (folder / "Returned").mkdir()
    (folder / "Returned" / name).write_bytes(content)
    with pytest.raises(UnsupportedExport, match="may be supervisor files for Mon Mar 2 to Sun Mar 8, 2026") as stopped:
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert name in str(stopped.value) and "save it as an Excel Workbook (.xlsx)" in str(stopped.value)


def test_a_review_file_too_old_to_read_back_stops_it(returned):
    folder, week = returned
    path = review_file(week, "Ola Office")
    workbook = openpyxl.load_workbook(path)
    del workbook["Punch Clock data"]  # as made before 0.11.0
    workbook.save(path)
    with pytest.raises(UnsupportedExport, match="can't read them") as stopped:
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert "Ola Office" in str(stopped.value)


def test_an_agency_persons_mistake_doesnt_hold_up_payroll_in_the_same_file(tmp_path):
    setup_settings()
    people = crew()
    people[3] = Person("Ann Temp", "AT-1", "Office", weekdays())  # now in Ola's file, with Cy
    source = tmp_path / "export.xlsx"
    build_workbook(people).save(source)
    week = process_export(source, tmp_path)
    Sheet(review_file(week, "Ola Office")).set("Ann Temp", WEEK_START, ADJUSTMENT, 7).save()
    assert len(make_payroll_files(tmp_path, today=NEXT_WEDNESDAY).payrolls) == 2
    Sheet(review_file(week, "Ola Office")).set("Cy Staff", WEEK_START, ADJUSTMENT, 7).save()
    with pytest.raises(UnsupportedExport) as stopped:
        make_payroll_files(tmp_path, today=NEXT_WEDNESDAY)
    assert "Cy Staff, Mon Mar 2" in str(stopped.value) and "Ann Temp" not in str(stopped.value)


def test_two_payrolls_that_would_get_the_same_file_name_are_refused(returned):
    folder, _ = returned
    employees = {**EMPLOYEES, "ES-1": {"name": "STAFF, EVE", "payroll": "Main/Payroll", "number": "12"}}
    write_settings(
        settings.file_path(),
        {"Paint": "Bea Boss", "Office": "Ola Office"},
        {"Paint": EIGHT_TO_FOUR_THIRTY, "Packing": EIGHT_TO_FOUR_THIRTY, "Office": EIGHT_TO_FOUR_THIRTY},
        employees=employees,
        payrolls=["Main Payroll", "Main/Payroll"],
        agencies=["Temp Staffing Inc."],
    )
    with pytest.raises(UnsupportedExport, match='would both be called "Main Payroll 2026-03-02.csv"'):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert not list(folder.glob("Payroll files*"))


def test_a_folder_too_deep_for_excel_is_refused(returned, monkeypatch):
    folder, _ = returned
    monkeypatch.setattr(reports, "EXCEL_PATH_LIMIT", len(str(folder)) + 20)
    with pytest.raises(UnsupportedExport, match="too long for Windows and Excel"):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert not list(folder.glob("Payroll files*"))


@pytest.mark.parametrize(
    "written, plain",
    [
        ("STAFF, EVE", "STAFF EVE"),
        ("ŻAK, ŁUCJA", "ZAK LUCJA"),
        ("Gómez-Peña, José", "Gomez-Pena Jose"),
        ("O'Brien,  Zoë", "O'Brien Zoe"),
        ("Søren Æsir", "Soren AEsir"),
        ('Lee "Junior" (night)', "Lee Junior night"),
        ("Strauß; Müller", "Strauss Muller"),
    ],
)
def test_names_in_the_import_file_are_plain_letters_without_commas(written, plain):
    assert plain_name(written) == plain
    assert plain.isascii() and "," not in plain


def test_accented_names_reach_the_file_in_plain_letters(returned):
    folder, _ = returned
    employees = {**EMPLOYEES, "CS-1": {"name": "ŻAK, ŁUCJA", "payroll": "Main Payroll", "number": "7"}}
    setup_settings(employees)
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Main Payroll 2026-03-02.csv")[1] == "ZAK LUCJA,7,RT,40.00,1"
    assert "ŻAK, ŁUCJA" in result.summary.read_text(encoding="utf-8")


def moved(tmp_path, other_people):
    """Cy moved to Other Org, where he has a new member code linked to the same number."""
    other = organization(
        {"Office": "Oli Other"}, {"Office": EIGHT_TO_FOUR_THIRTY},
        employees={"CY-2": {"name": "STAFF, CY", "payroll": "Main Payroll", "number": "7"}},
    )
    setup_settings(others={"Other Org": other})
    for company, people in ((COMPANY, crew()), ("Other Org", other_people)):
        source = tmp_path / f"export {company}.xlsx"
        build_workbook(people, company=company).save(source)
        process_export(source, tmp_path)
    return make_payroll_files(tmp_path, today=NEXT_WEDNESDAY)


def test_a_moved_employees_old_code_with_no_hours_is_no_trouble(tmp_path):
    result = moved(tmp_path, [Person("Cy Staff", "CY-2", "Office", [])])
    assert read(result.folder / "Main Payroll 2026-03-02.csv")[1:] == ["STAFF CY,7,RT,40.00,1"]


def test_hours_under_both_codes_in_one_week_are_left_out_and_listed(tmp_path):
    result = moved(tmp_path, [Person("Cy Staff", "CY-2", "Office", shift(0))])
    assert not (result.folder / "Main Payroll 2026-03-02.csv").exists()  # Cy was its only one with hours
    assert any(
        w.startswith("Left out of Main Payroll: STAFF, CY (7) has hours this week in both Example Co. and Other Org.")
        for w in result.warnings
    )


def two_companies(tmp_path, runs=None, other_employees=None):
    """Example Co. and Other Org, each with its own payroll run unless ``runs`` says otherwise."""
    other = organization(
        {"Office": "Oli Other"}, {"Office": EIGHT_TO_FOUR_THIRTY},
        employees=other_employees or {"OB-1": {"name": "OTHER, BEA", "payroll": "Third Payroll", "number": "5"}},
    )
    setup_settings(others={"Other Org": other})
    runs = runs if runs is not None else {"EXAMPLE": [COMPANY], "OTHER": ["Other Org"]}
    update_accounting(settings.file_path(), payroll_runs=runs)
    for company, people in ((COMPANY, crew()), ("Other Org", [Person("Bea Other", "OB-1", "Office", weekdays())])):
        source = tmp_path / f"export {company}.xlsx"
        build_workbook(people, company=company).save(source)
        process_export(source, tmp_path)


def test_each_payroll_run_reads_only_its_own_organizations(tmp_path):
    two_companies(tmp_path)
    example = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="EXAMPLE")
    assert example.folder.name == "Payroll files EXAMPLE 2026-03-02 to 2026-03-08" and example.run == "EXAMPLE"
    assert [p.payroll for p in example.payrolls] == ["Main Payroll", "Second Payroll"]
    assert all("Other Org" not in w and "Third Payroll" not in w for w in example.warnings)
    assert {f.company for f in example.files} == {COMPANY}
    other = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="OTHER")
    assert [p.payroll for p in other.payrolls] == ["Third Payroll"] and len(other.files) == 1
    assert read(other.folder / "Third Payroll 2026-03-02.csv")[1:] == ["OTHER BEA,5,RT,40.00,1"]
    assert payroll_summary(other).startswith("Done. The OTHER payroll files for Mon Mar 2 to Sun Mar 8, 2026")


def test_a_payroll_paying_people_in_two_runs_says_to_import_both(tmp_path):
    two_companies(tmp_path, other_employees={"OB-1": {"name": "OTHER, BEA", "payroll": "Main Payroll", "number": "5"}})
    result = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="OTHER")
    assert read(result.folder / "Main Payroll 2026-03-02.csv")[1:] == ["OTHER BEA,5,RT,40.00,1"]
    assert "Main Payroll also pays people in EXAMPLE. Import that file too" in " ".join(result.warnings)


def test_another_runs_unreadable_file_doesnt_stop_this_one(tmp_path):
    two_companies(tmp_path)
    (tmp_path / "Other Org - Oli Other - Office - 2026-03-02 (copy).xlsx").write_bytes(b"password")
    assert make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="EXAMPLE").payrolls
    with pytest.raises(UnsupportedExport, match="can't read them"):
        make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="OTHER")


@pytest.mark.parametrize(
    "runs, message",
    [
        ({"EXAMPLE": [COMPANY]}, "payroll_runs leaves out Other Org"),
        ({"EXAMPLE": [COMPANY, "Other Org"], "OTHER": ["other org"]}, "Other Org is already in EXAMPLE"),
        ({"EXAMPLE": [COMPANY], "OTHER": ["Other Orgs"]}, '"Other Orgs" isn\'t one of the organizations'),
        ({"EXAMPLE": [COMPANY], "OTHER": "Other Org"}, "should list organizations in quotes"),
        ({"EXAMPLE": [COMPANY], " ": ["Other Org"]}, "each one needs a name"),
    ],
)
def test_payroll_run_mistakes_are_refused(tmp_path, runs, message):
    with pytest.raises(UnsupportedExport, match="has a mistake in it") as stopped:
        two_companies(tmp_path, runs)
        settings.load_full()
    assert message in str(stopped.value)


def test_the_window_has_a_button_per_payroll_run():
    assert payroll_button_names(["EXAMPLE", "OTHER"]) == [("EXAMPLE Payroll Files...", "EXAMPLE"), ("OTHER Payroll Files...", "OTHER")]
    assert payroll_button_names([]) == [("Make the payroll files...", None)]


# --- Contractors: paid up to a weekly cap, with the rest billed to their company ----------------------

CONTRACTOR_FILE = "Contractor hours - Bay Contracting 2026-03-02.pdf"


def capped_eve(cap, contractor="Bay Contracting"):
    """Eve punches 46 hours: 9 on Monday, 8 on Tuesday to Friday and 5 on Saturday, which is all overtime."""
    return {**EMPLOYEES, "ES-1": {**EMPLOYEES["ES-1"], "weekly_hours_cap": cap, "contractor": contractor}}


def contractor_text(path):
    """The whole PDF as one line of text."""
    return " ".join(" ".join(page.extract_text().split()) for page in PdfReader(path).pages)


def contractor_rows(path):
    """Each row of the table as (employee, number, organization, hours), then the total's hours, as text."""
    text = contractor_text(path).split("Hours over the weekly cap ")[1].split(" Punch Clock ")[0]
    total = text.split(" Total ")[1]
    people = re.findall(r"(\S.*?, .*?) (\d+) (.*?) (\d+\.\d\d)(?= [A-Z]|$| Total)", text.split(" Total ")[0])
    return [(name, number, organization, hours) for name, number, organization, hours in people], total


def test_a_contractors_hours_over_the_cap_are_billed_to_their_company_and_the_rest_is_paid_as_regular(returned):
    folder, _ = returned
    setup_settings(capped_eve(44))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    # 46 hours with a cap of 44: all 44 go to payroll as regular hours, with no overtime line.
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,44.00,1"]
    assert [(p.payroll, p.regular, p.overtime) for p in result.payrolls] == [("Main Payroll", 2400, 0), ("Second Payroll", 2640, 0)]
    assert sorted(p.name for p in result.folder.iterdir()) == [
        CONTRACTOR_FILE, "Main Payroll 2026-03-02.csv", "Payroll summary 2026-03-02.txt", "Second Payroll 2026-03-02.csv",
    ]
    assert [(c.contractor, c.path.name, c.over) for c in result.contractors] == [("Bay Contracting", CONTRACTOR_FILE, 120)]
    assert contractor_rows(result.folder / CONTRACTOR_FILE) == ([("STAFF, EVE", "12", COMPANY, "2.00")], "2.00")


def test_the_contractor_pdf_says_who_and_what_week_and_has_no_mention_of_overtime(returned):
    folder, _ = returned
    setup_settings(capped_eve(44))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    text = contractor_text(result.folder / CONTRACTOR_FILE)
    assert text.startswith("Bay Contracting: hours to bill Mon Mar 2 to Sun Mar 8, 2026")
    assert "7.75 is 7 hours 45 minutes" in text and "overtime" not in text.lower()
    assert "Employee Employee number Organization Hours over the weekly cap STAFF, EVE 12 Example Co. 2.00 Total 2.00" in text
    assert len(PdfReader(result.folder / CONTRACTOR_FILE).pages) == 1


def test_a_long_contractor_list_runs_over_to_more_pages_with_the_total_on_the_last(tmp_path):
    from punch_clock.contractor_report import write_contractor_pdf
    from punch_clock.payroll_files import PayrollLine

    lines = [PayrollLine(f"PERSON, NO{n}", str(n), 0, 0, COMPANY, 2400, "Bay Contracting", 60) for n in range(1, 72)]
    write_contractor_pdf("Bay Contracting", WEEK_START, lines, tmp_path / "long.pdf")
    pages = [" ".join(p.extract_text().split()) for p in PdfReader(tmp_path / "long.pdf").pages]
    assert len(pages) == 3 and " Total 71.00" in pages[-1] and all("Total" not in p for p in pages[:-1])
    assert "PERSON, NO71" in pages[-1] and "PERSON, NO1 " in pages[0]


def test_a_contractor_under_their_cap_is_paid_everything_as_regular_and_nothing_is_billed(returned):
    folder, _ = returned
    setup_settings(capped_eve(50))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,46.00,1"]  # no OT line
    assert result.contractors == () and not any(p.name.startswith("Contractor") for p in result.folder.iterdir())


def test_a_contractor_exactly_at_their_cap_has_nothing_billed(returned):
    folder, _ = returned
    setup_settings(capped_eve(46))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,46.00,1"]
    assert result.contractors == ()


def test_a_cap_below_the_regular_hours_bills_the_rest_without_any_overtime_pay(returned):
    folder, _ = returned
    setup_settings(capped_eve(30))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,30.00,1"]
    assert contractor_rows(result.folder / CONTRACTOR_FILE) == ([("STAFF, EVE", "12", COMPANY, "16.00")], "16.00")


def test_a_typed_week_total_is_what_the_cap_applies_to(returned):
    folder, week = returned
    setup_settings(capped_eve(40))
    Sheet(review_file(week, "Bea Boss")).set("Eve Staff", WEEK_TOTAL, OVERRIDE, 47.25).save()
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert read(result.folder / "Second Payroll 2026-03-02.csv")[1:] == ["STAFF EVE,12,RT,40.00,1"]
    assert contractor_rows(result.folder / CONTRACTOR_FILE)[1] == "7.25"


def test_the_summary_and_the_window_say_who_is_billed(returned):
    folder, _ = returned
    setup_settings(capped_eve(44))
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    text = result.summary.read_text(encoding="utf-8")
    assert "capped at 44.00, 2.00 billed to Bay Contracting" in text
    assert f"Bay Contracting: 1 person, 2.00 hours over their weekly caps, to bill. Not in the payroll files. File: {CONTRACTOR_FILE}" in text
    assert "STAFF, EVE" in text.split("Bay Contracting: 1 person")[1]
    window = payroll_summary(result)
    assert f"{CONTRACTOR_FILE}: 1 employee, 2.00 hours over the weekly cap, to bill. Not in the PowerPay files." in window


def test_nothing_about_contractors_without_any(returned):
    folder, _ = returned
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert "billed" not in result.summary.read_text(encoding="utf-8") and "Contractor" not in payroll_summary(result)


def test_a_contractor_with_no_hours_is_left_out_like_anyone_else(returned):
    folder, _ = returned
    setup_settings({**EMPLOYEES, "FS-1": {**EMPLOYEES["FS-1"], "weekly_hours_cap": 20, "contractor": "Bay Contracting"}})
    result = make_payroll_files(folder, today=NEXT_WEDNESDAY)
    assert result.contractors == () and read(result.folder / "Main Payroll 2026-03-02.csv")[1:] == ["STAFF CY,7,RT,40.00,1"]


def test_each_contractor_company_gets_its_own_file(tmp_path):
    employees = {
        **capped_eve(44),
        "CS-1": {**EMPLOYEES["CS-1"], "weekly_hours_cap": 38.25, "contractor": "Harbor Staffing"},
    }
    setup_settings(employees, contractors=("Bay Contracting", "Harbor Staffing"))
    source = tmp_path / "export.xlsx"
    build_workbook(crew()).save(source)
    process_export(source, tmp_path)
    result = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY)
    assert [(c.contractor, c.over) for c in result.contractors] == [("Bay Contracting", 120), ("Harbor Staffing", 105)]
    harbor = contractor_rows(result.folder / "Contractor hours - Harbor Staffing 2026-03-02.pdf")
    assert harbor == ([("STAFF, CY", "7", COMPANY, "1.75")], "1.75")
    assert read(result.folder / "Main Payroll 2026-03-02.csv")[1:] == ["STAFF CY,7,RT,38.25,1"]


def test_someone_left_out_for_hours_under_two_codes_is_not_billed(tmp_path):
    link = {"name": "STAFF, CY", "payroll": "Main Payroll", "number": "7", "weekly_hours_cap": 20, "contractor": "Bay Contracting"}
    other = organization({"Office": "Oli Other"}, {"Office": EIGHT_TO_FOUR_THIRTY}, employees={"CY-2": link})
    employees = {**EMPLOYEES, "CS-1": link}
    setup_settings(employees, others={"Other Org": other})
    for company, people in ((COMPANY, crew()), ("Other Org", [Person("Cy Staff", "CY-2", "Office", shift(0))])):
        source = tmp_path / f"export {company}.xlsx"
        build_workbook(people, company=company).save(source)
        process_export(source, tmp_path)
    result = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY)
    assert result.contractors == () and not (result.folder / "Main Payroll 2026-03-02.csv").exists()
    assert any(w.startswith("Left out of Main Payroll: STAFF, CY (7)") for w in result.warnings)


def test_with_payroll_runs_a_contractor_file_is_only_in_its_own_runs_folder(tmp_path):
    cap = {"weekly_hours_cap": 30, "contractor": "Bay Contracting"}
    other = organization(
        {"Office": "Oli Other"}, {"Office": EIGHT_TO_FOUR_THIRTY},
        employees={"OB-1": {"name": "OTHER, BEA", "payroll": "Third Payroll", "number": "5", **cap}},
    )
    setup_settings(capped_eve(44), others={"Other Org": other})
    update_accounting(settings.file_path(), payroll_runs={"EXAMPLE": [COMPANY], "OTHER": ["Other Org"]})
    for company, people in ((COMPANY, crew()), ("Other Org", [Person("Bea Other", "OB-1", "Office", weekdays())])):
        source = tmp_path / f"export {company}.xlsx"
        build_workbook(people, company=company).save(source)
        process_export(source, tmp_path)
    example = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="EXAMPLE")
    other_run = make_payroll_files(tmp_path, today=NEXT_WEDNESDAY, run="OTHER")
    assert contractor_rows(example.folder / CONTRACTOR_FILE)[0][0][:2] == ("STAFF, EVE", "12")
    assert contractor_rows(other_run.folder / CONTRACTOR_FILE)[0][0][:2] == ("OTHER, BEA", "5")
    assert "OTHER, BEA" not in contractor_text(example.folder / CONTRACTOR_FILE)
    assert "STAFF, EVE" not in contractor_text(other_run.folder / CONTRACTOR_FILE)


def test_a_contractor_file_name_too_long_for_a_path_is_checked_like_the_others(returned, monkeypatch):
    folder, _ = returned
    setup_settings(capped_eve(44))
    monkeypatch.setattr(reports, "EXCEL_PATH_LIMIT", len(str(folder / FOLDER)) + 10)
    with pytest.raises(UnsupportedExport):
        make_payroll_files(folder, today=NEXT_WEDNESDAY)
