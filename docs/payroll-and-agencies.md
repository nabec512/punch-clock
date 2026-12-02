# Payroll and agency hours: plan and progress

Punch Clock makes each week's supervisor reports. The next step takes the hours the supervisors approved and prepares them for whoever pays each employee, so accounting no longer types them in by hand. This page records what has been decided, what's done, and what's next. Real names, companies and numbers stay in the private settings file, never here.

## How people are paid

- Most employees are paid weekly through payroll in PowerPay. Their approved hours will go in a file imported into PowerPay.
- Some are employed through staffing agencies and paid **every two weeks**. The company sends each agency its people's hours, and the agency bills for them.
- Where someone punches and who pays them are separate. The Jibble organization and position decide their supervisor and schedule, as they do now. The company on the books decides their payroll, and it can be a different company. So each employee is linked one by one, with no default for an organization.
- Employee numbers are only unique within one payroll, and an import replaces the hours of each employee it lists. So there's one complete import file per payroll, and it can include people from several Jibble organizations.
- Each employee punches in one Jibble organization. Someone who moves is taken out of the old one, so their hours are never in two exports.

## Done

**0.11.0: the settings file says who pays each employee.** Under `employees` in each organization's section, each member code has either a payroll and employee number, or an agency. The payrolls and agencies are listed at the top of the file. The README explains the layout under "Who pays each employee". Once anyone is linked, every report run names the employees who aren't yet, so they can be added before payday.

**0.11.0: approved hours can be read back from a returned review spreadsheet** (`approved_hours.py`).
- Each review spreadsheet carries a very hidden sheet with every row's member code and the fixed figures its formulas were built from. So a returned file says who each row is without relying on names, which aren't unique.
- The reader takes only what a supervisor can change: adjustments, hours typed for incomplete punches and comments. It works each day and week out again with the same rules as the rest of the app. Where the file holds Excel's own results, they must agree.
- Anything that stops an employee's hours being used is listed in plain words, for the whole file at once: incomplete punches with no hours typed, an adjustment that isn't in 15-minute steps or would go below zero, typed hours that aren't a length of time, and a locked cell that was typed over.
- A file that isn't a review file, whose rows were moved, or that was made before 0.11.0, is refused.
- Checked with real Excel: a file edited and saved in Excel, with an adjustment and typed hours, reads back with the same totals Excel shows and no problems.

**0.11.0: agency hours every two weeks** (`agency_hours.py`, `agency_workbook.py`, the **Make the agency hours...** button).
- Modelled on the spreadsheet accounting already sends: the agency's company name and email (TO), the company sending the hours (FROM), and a row per person. A short table gives each person's two-week regular hours, overtime hours and lunch, and a detail by week below it gives each week's regular hours, overtime hours and lunch days, with weeks labelled by their Monday. Accounting found that clearer than one wide row per person. It's an Excel file, as accounting uses Excel.
- Accounting picks one folder, and every review file in it or below it from the last pay period that has ended is read again. This settles where approved files are kept for agencies: anywhere, as long as both weeks are in one folder. A file found twice is refused, as is a file with agency staff whose hours can't be used yet. Supervisors with no file for a week, and anyone not linked, are listed when it's done.
- One file per agency for each company sending hours. That's set per organization (`agencies_paid_by`), not by where people punch, because one company pays the agency staff of several organizations.
- Lunch is charged per scheduled day worked, at `agency_pay.lunch_per_day`, which can change from year to year. Weekend hours on a day off have no lunch. Lunch is optional for employees, so accounting changes the lunch days before sending. The amount and the totals are formulas, checked in real Excel.
- The cycle is counted in two-week steps from `agency_pay.period_starts`. Each period is processed on the Wednesday after it ends. The real starting Monday is only in the private settings file.

**0.11.0: weekly payroll files** (`payroll_files.py`, the **Make the payroll files...** button). One PowerPay import CSV per payroll for the last full week, in the layout below, with RT and OT on every payroll for now. A summary beside the files lists everyone's hours to check against PowerPay. Anyone not linked stops it, agency staff are left out, and an organization in the settings file with no file for the week is listed. Returned files are found the same way as for the agencies: anywhere in one chosen folder.

**Documented: changing payroll or organization** in the README, under [When someone changes payroll or organization](../README.md#when-someone-changes-payroll-or-organization). Open gap: two payroll buttons can't see each other's files, so someone with hours under both codes in one week isn't caught.

**0.11.0: the accounting folder** (`archive.py`, the **Receive returned files...** button). Settles where approved files are kept: one folder on a share only accounting can open, named by `accounting_folder` in the settings file, where the app files each returned spreadsheet by organization and week, keeps replaced versions in `history`, and logs a fingerprint of each in `receipts.csv`. The payroll and agency steps read only from there and refuse anything changed outside the app. Choosing a week other than the last one is now possible to add, as every week is kept.

**0.12.0: a week total override in the review spreadsheet.** Supervisors can type a whole week's total hours, as a plain number like `42.5`, in the Week total row's yellow cell (a new column, `Week total override`, after Total approved hours) instead of making many day adjustments. Regular hours are paid up to the employee's scheduled week, the sum of their scheduled days (40 hours with no schedule), and the rest is overtime (`hours.week_hours_from_total`, `hours.typed_week_minutes`). The company's schedules are all 40 hours, but a longer one is followed, not stopped at 40. The review sheet's formulas switch on the cell, the data sheet's format is 2 (format 1 files are still read), and `approved_hours.py` reads and checks the override again, lists a bad one, and no longer needs hours typed on incomplete days when there is one. The payroll summary lists each typed week to check. The agency step counts a lunch day for each scheduled day with punches then (none for 0 hours), and warns accounting to check lunch days for those weeks.

**0.12.0: contractors, paid up to a weekly cap** (`weekly_hours_cap` and `contractor` on an employee's payroll link, `hours.split_at_cap`, `contractor_report.py`). For the few employees who are contractors: the payroll files pay every hour up to the cap as regular hours, and each contractor company with hours over it gets a weekly PDF of them beside the payroll files, made in the same run, to check against its invoice. Contractors are paid weekly, like payroll. One employee has one contractor. Open for accounting: whether a contractor company ever invoices every two weeks (the PDF is weekly), and whether a company ever needs more on the PDF than a name, such as an invoice address or reference.

## Waiting on

- **Whether every payroll uses the same earning codes.** One payroll's codes are known: RT (Regular Hours) and OT (Overtime Hours, 1.5x), both paid in hours. They're assumed for every payroll for now and built into `payroll_files.py`. If a payroll turns out to differ, its codes go in the settings file.

## PowerPay import layout

PowerPay's custom import is set up once per company as an Employee Timesheet template, built from a sample file: comma-separated, with a header row. Punch Clock writes these columns, matched in the template to the PowerPay field in brackets: employee_name (left unmatched, so accounting can tell who each line is; plain ASCII with no commas, as the guides don't say how quotes or accents are handled), employee_number (Employee Number), earning_code (Earning Code), hours (Hours), applicable_period (Applicable Period, 1 for part or all of one week). One line per employee per earning code, with hours as decimals to two places.

From PowerPay's File Import Guide: an import replaces every timesheet entry already in that payroll run for each employee it lists, including anything keyed by hand, and leaves everyone else alone. So the file must hold each employee's complete hours, and accounting imports first, then keys stat holidays (XT), sick days (QT) and vacation. Importing again replaces the earlier import. A line with a mistake, such as an unknown employee number, is skipped on its own.

## Next

1. **Set up the template in PowerPay** and import one week into a test or open run, to confirm PowerPay reads the file as expected.
2. **Run alongside the manual process** for a few weeks, and compare the results with what accounting entered, before relying on it.

## Still to decide

- How holidays, vacation and sick days for hourly staff are handled: they aren't in Jibble's punches.
