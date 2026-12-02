"""Export company-career findings to a separate Excel workbook."""

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter


DEFAULT_OUTPUT_PATH = Path("data/reports/company_careers_jobs.xlsx")
JOB_HEADERS = [
    "Company",
    "Job Title",
    "Location",
    "Resume Match Score (%)",
    "Matching Skills",
    "Missing Skills",
    "Experience",
    "Date Posted",
    "Job URL",
    "Application Status",
    "Open Job",
    "Application Date",
    "Follow-up Date",
    "Notes",
    "Employment Type",
    "Date Found",
    "Job Description",
    "ATS Platform",
    "Page Checked",
    "Score Category",
    "Role Match",
    "Matched Target Role",
    "Skill Component Score (%)",
    "Experience Match",
    "Location Preference Match",
    "Matched Location Preference",
    "Education Match",
    "Education Match Score (%)",
    "Matched Education",
    "Required Education",
    "Freshness Score (%)",
    "Scoring Breakdown",
    "Match Reasons",
]

TRACKING_FIELDS = (
    "Application Status",
    "Application Date",
    "Follow-up Date",
    "Notes",
)

JOB_COLUMN_WIDTHS = {
    "Company": 24,
    "Job Title": 32,
    "Location": 24,
    "Resume Match Score (%)": 18,
    "Matching Skills": 32,
    "Missing Skills": 32,
    "Experience": 20,
    "Date Posted": 20,
    "Job URL": 42,
    "Application Status": 20,
    "Open Job": 14,
    "Application Date": 18,
    "Follow-up Date": 18,
    "Notes": 36,
    "Employment Type": 20,
    "Date Found": 22,
    "Job Description": 48,
    "ATS Platform": 20,
    "Page Checked": 22,
    "Score Category": 20,
    "Role Match": 16,
    "Matched Target Role": 24,
    "Skill Component Score (%)": 22,
    "Experience Match": 18,
    "Location Preference Match": 24,
    "Matched Location Preference": 28,
    "Education Match": 18,
    "Education Match Score (%)": 22,
    "Matched Education": 32,
    "Required Education": 32,
    "Freshness Score (%)": 20,
    "Scoring Breakdown": 48,
    "Match Reasons": 48,
}


def _match_status(value):
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "Not specified"


def _format_values(value):
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return ""


def _format_score_breakdown(components):
    return "; ".join(
        f"{component['factor']}: {component['score']:g} x "
        f"{component['weight']:g}"
        for component in (components or [])
    )


def _score_component(components, factor):
    return next(
        (
            component["score"]
            for component in (components or [])
            if component.get("factor") == factor
        ),
        None,
    )


def _job_url_key(url):
    value = str(url or "").strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        return value
    return urlunsplit((
        parsed.scheme.casefold(),
        parsed.netloc.casefold(),
        parsed.path,
        parsed.query,
        "",
    ))


def _deduplicate_jobs(jobs):
    """Keep one row per canonical job URL, filling gaps from duplicates."""
    jobs_by_url = {}
    unique_jobs = []
    for source_job in jobs:
        job = dict(source_job)
        key = _job_url_key(job.get("job_url"))
        if not key:
            unique_jobs.append(job)
            continue
        existing = jobs_by_url.get(key)
        if existing is None:
            jobs_by_url[key] = job
            unique_jobs.append(job)
            continue
        for field, value in job.items():
            if existing.get(field) in (None, "", []):
                existing[field] = value
    return unique_jobs


def _read_previous_tracking(output_path):
    """Load editable tracking cells keyed by job URL from a prior report."""
    if not output_path.exists():
        return {}
    workbook = load_workbook(output_path, read_only=True, data_only=True)
    try:
        tracking_by_url = {}
        for sheet_name in ("All Jobs", "Matched Jobs"):
            if sheet_name not in workbook.sheetnames:
                continue
            rows = workbook[sheet_name].iter_rows(values_only=True)
            headers = next(rows, ())
            indexes = {
                str(header).strip(): index
                for index, header in enumerate(headers)
                if header is not None
            }
            url_index = indexes.get("Job URL")
            if url_index is None:
                continue
            for row in rows:
                url = row[url_index] if url_index < len(row) else None
                key = _job_url_key(url)
                if not key or key in tracking_by_url:
                    continue
                tracking_by_url[key] = {
                    field: (
                        row[index]
                        if index < len(row) and row[index] is not None
                        else ""
                    )
                    for field in TRACKING_FIELDS
                    if field in indexes
                    for index in (indexes[field],)
                }
        return tracking_by_url
    finally:
        workbook.close()


def _format_sheet(sheet, headers, rows, table_name=None):
    sheet.append(headers)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows) + 1)}"
    sheet.row_dimensions[1].height = 32

    header_fill = PatternFill("solid", fgColor="17365D")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )

    for row in rows:
        sheet.append(row)
        row_number = sheet.max_row
        for cell in sheet[row_number]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        if "Resume Match Score (%)" in headers:
            score_cell = sheet.cell(
                row_number, headers.index("Resume Match Score (%)") + 1
            )
            score_cell.number_format = '0.00"%"'
        for url_header in ("Job URL", "Page URL", "Careers URL"):
            if url_header not in headers:
                continue
            url_index = headers.index(url_header) + 1
            url = sheet.cell(row_number, url_index).value
            if isinstance(url, str) and url.startswith(("https://", "http://")):
                url_cell = sheet.cell(row_number, url_index)
                url_cell.hyperlink = url
                url_cell.style = "Hyperlink"
                if "Open Job" in headers and url_header == "Job URL":
                    link_cell = sheet.cell(
                        row_number,
                        headers.index("Open Job") + 1,
                    )
                    link_cell.hyperlink = url
                    link_cell.value = "OPEN JOB"
                    link_cell.style = "Hyperlink"
        sheet.row_dimensions[row_number].height = 32

    if "Resume Match Score (%)" in headers:
        score_header = sheet.cell(
            1, headers.index("Resume Match Score (%)") + 1
        )
        score_header.comment = Comment(
            "Project profile-relevance estimate, not an employer ATS score "
            "or a guarantee of interview or selection.",
            "AI Job Search Assistant",
        )
    if "Scoring Breakdown" in headers:
        breakdown_header = sheet.cell(
            1, headers.index("Scoring Breakdown") + 1
        )
        breakdown_header.comment = Comment(
            "Each available component is shown as score x configured weight. "
            "The existing scorer normalizes by the weights of available "
            "components.",
            "AI Job Search Assistant",
        )
    if "Application Status" in headers:
        sheet.cell(
            1, headers.index("Application Status") + 1
        ).comment = Comment(
            "Opening a job link does not submit an application. This field "
            "defaults to Not recorded and must be updated manually.",
            "AI Job Search Assistant",
        )

    for index in range(1, len(headers) + 1):
        header = headers[index - 1]
        if header in JOB_COLUMN_WIDTHS:
            sheet.column_dimensions[get_column_letter(index)].width = (
                JOB_COLUMN_WIDTHS[header]
            )
            continue
        sheet.column_dimensions[get_column_letter(index)].width = min(
            48,
            max(16, max(
                (len(str(sheet.cell(row, index).value or ""))
                 for row in range(1, sheet.max_row + 1)),
                default=16,
            ) + 2),
        )

    if rows and table_name:
        table = Table(
            displayName=table_name,
            ref=f"A1:{get_column_letter(len(headers))}{len(rows) + 1}",
        )
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        sheet.add_table(table)


def _job_row(job, tracking=None):
    tracking = tracking or {}
    score = job.get("match_score")
    return [
        job.get("company", ""),
        job.get("title", ""),
        job.get("location", ""),
        round(float(score), 2) if score is not None else None,
        ", ".join(job.get("matching_skills", [])),
        ", ".join(job.get("missing_skills", [])),
        job.get("experience", ""),
        job.get("posted", ""),
        job.get("job_url", ""),
        tracking.get("Application Status") or "Not recorded",
        "",
        tracking.get("Application Date", ""),
        tracking.get("Follow-up Date", ""),
        tracking.get("Notes", ""),
        job.get("employment_type", ""),
        job.get("scraped_at", ""),
        str(job.get("description", ""))[:32767],
        job.get("ats_platform", ""),
        job.get("checked_at", ""),
        job.get("score_category", ""),
        _match_status(job.get("role_match")),
        job.get("matched_target_role", ""),
        _score_component(job.get("score_breakdown"), "Skills"),
        _match_status(job.get("experience_match")),
        _match_status(job.get("location_preference_match")),
        job.get("matched_location_preference", ""),
        _match_status(job.get("education_match")),
        job.get("education_match_score"),
        _format_values(job.get("matched_education")),
        _format_values(job.get("required_education")),
        job.get("freshness_score"),
        _format_score_breakdown(job.get("score_breakdown")),
        "; ".join(job.get("matching_reasons", [])),
    ]


def export_company_careers_report(
    jobs: list[dict],
    company_results: list[dict],
    minimum_score: float = 70,
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    job_errors: list[dict] | None = None,
    include_equal_score: bool = False,
    page_checks: list[dict] | None = None,
) -> Path:
    """Write discovered jobs, page checks, and threshold matches to Excel."""
    output_path = Path(output_path)
    previous_tracking = _read_previous_tracking(output_path)
    jobs = _deduplicate_jobs(jobs)
    jobs = sorted(
        jobs,
        key=lambda job: float(job.get("match_score") or 0),
        reverse=True,
    )
    tracking_for_job = {
        _job_url_key(job.get("job_url")): previous_tracking.get(
            _job_url_key(job.get("job_url")),
            {},
        )
        for job in jobs
        if _job_url_key(job.get("job_url"))
    }
    matched_jobs = [
        job for job in jobs
        if job.get("match_score") is not None
        and (
            job["match_score"] >= minimum_score
            if include_equal_score
            else job["match_score"] > minimum_score
        )
    ]

    workbook = Workbook()
    matched_sheet = workbook.active
    matched_sheet.title = "Matched Jobs"
    _format_sheet(
        matched_sheet,
        JOB_HEADERS,
        [
            _job_row(
                job,
                tracking_for_job.get(_job_url_key(job.get("job_url"))),
            )
            for job in matched_jobs
        ],
        table_name="CompanyMatchedJobs",
    )
    all_sheet = workbook.create_sheet("All Jobs")
    _format_sheet(
        all_sheet,
        JOB_HEADERS,
        [
            _job_row(
                job,
                tracking_for_job.get(_job_url_key(job.get("job_url"))),
            )
            for job in jobs
        ],
        table_name="CompanyAllJobs",
    )

    summary_headers = [
        "Company",
        "Careers URL",
        "Status",
        "Pages Visited",
        "Jobs Found",
        "Preferred-location Jobs",
        (
            f"Jobs At/Above {minimum_score}%"
            if include_equal_score
            else f"Jobs Above {minimum_score}%"
        ),
        "Details",
        "Country",
        "ATS Platforms",
        "Last Checked",
    ]
    summary_rows = []
    for result in company_results:
        summary_rows.append([
            result.get("company", ""),
            result.get("careers_url", ""),
            result.get("status", ""),
            result.get("pages_visited", 0),
            result.get("jobs_found", 0),
            result.get("preferred_location_jobs", result.get("jobs_found", 0)),
            result.get("matched_jobs", 0),
            result.get("details", ""),
            result.get("country", ""),
            result.get("ats_platforms", ""),
            result.get("checked_at", ""),
        ])
    summary_sheet = workbook.create_sheet("Company Summary")
    _format_sheet(
        summary_sheet,
        summary_headers,
        summary_rows,
        table_name="CompanyCareersSummary",
    )

    skills_rows = []
    for job in jobs:
        for skill in job.get("matching_skills", []):
            skills_rows.append([
                job.get("company", ""),
                job.get("title", ""),
                skill,
                "Matched",
                job.get("match_score"),
                job.get("job_url", ""),
            ])
        for skill in job.get("missing_skills", []):
            skills_rows.append([
                job.get("company", ""),
                job.get("title", ""),
                skill,
                "Missing",
                job.get("match_score"),
                job.get("job_url", ""),
            ])
    skills_sheet = workbook.create_sheet("Skills Analysis")
    skills_headers = [
        "Company",
        "Job Title",
        "Skill",
        "Candidate Match",
        "Resume Match Score (%)",
        "Job URL",
    ]
    _format_sheet(
        skills_sheet,
        skills_headers,
        skills_rows,
        table_name="CompanySkillsAnalysis",
    )
    if skills_rows:
        skills_sheet.conditional_formatting.add(
            f"E2:E{len(skills_rows) + 1}",
            ColorScaleRule(
                start_type="num",
                start_value=0,
                start_color="F8696B",
                mid_type="num",
                mid_value=60,
                mid_color="FFEB84",
                end_type="num",
                end_value=100,
                end_color="63BE7B",
            ),
        )

    error_rows = [
        [
            error.get("company", ""),
            error.get("job_url", ""),
            error.get("error", ""),
        ]
        for error in (job_errors or [])
    ]
    error_sheet = workbook.create_sheet("Scrape Errors")
    _format_sheet(
        error_sheet,
        ["Company", "Job URL", "Error"],
        error_rows,
        table_name="CompanyScrapeErrors",
    )
    page_check_rows = [
        [
            check.get("company", ""),
            check.get("url", ""),
            check.get("checked_at", ""),
            check.get("method", ""),
            check.get("ats_platform", ""),
            check.get("status", ""),
            check.get("jobs_found", 0),
            check.get("error", ""),
        ]
        for check in (page_checks or [])
    ]
    page_check_sheet = workbook.create_sheet("Page Checks")
    _format_sheet(
        page_check_sheet,
        [
            "Company",
            "Page URL",
            "Checked At",
            "Retrieval Method",
            "ATS Platform",
            "Status",
            "Jobs Found",
            "Error",
        ],
        page_check_rows,
        table_name="CompanyPageChecks",
    )

    generated_at = datetime.now().astimezone()
    workbook.properties.created = generated_at.astimezone(
        timezone.utc
    ).replace(tzinfo=None)
    workbook.properties.modified = workbook.properties.created
    report_info = workbook.create_sheet("Report Info")
    _format_sheet(
        report_info,
        ["Report Property", "Value"],
        [
            ["Generated At", generated_at.isoformat(timespec="seconds")],
            ["Minimum Match Score", minimum_score],
            [
                "Threshold Rule",
                "At or above"
                if include_equal_score
                else "Strictly above",
            ],
            ["Unique Jobs Exported", len(jobs)],
            ["Jobs In Matched Jobs", len(matched_jobs)],
        ],
        table_name="CompanyReportInfo",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
    print(
        f"Company careers report saved: {output_path} "
        f"({len(matched_jobs)} jobs "
        f"{'at/above' if include_equal_score else 'above'} "
        f"{minimum_score}%)."
    )
    return output_path
