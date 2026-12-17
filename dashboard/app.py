"""Streamlit entry point for the local AI Job Search Assistant dashboard."""

from collections.abc import Mapping
from datetime import date
import json
import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import yaml

from dashboard.data import (
    count_by,
    dashboard_metrics,
    filter_jobs,
    load_jobs,
    parse_match_score,
    score_distribution,
)
from dashboard.errors import DashboardDataError
from dashboard.skills_gap import skills_gap_analysis
from dashboard.tracker import (
    TRACKER_STATUSES,
    load_application_tracker_history,
    save_application_tracker_entry,
)


ROOT = Path(
    os.environ.get("AI_JOB_ASSISTANT_ROOT")
    or Path(__file__).resolve().parents[1]
)
NAVIGATION = [
    "Dashboard",
    "My Profile",
    "Job Search",
    "Company Careers",
    "Matched Jobs",
    "Resume Assistant",
    "Application Tracker",
    "Skills Gap Analysis",
    "Settings",
    "About / Contribute",
]
TABLE_FIELDS = [
    "title",
    "company",
    "location",
    "experience",
    "source",
    "posted",
    "match_score",
    "status",
    "date_found",
    "job_url",
]


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file:
            data = yaml.safe_load(file)
    except (OSError, yaml.YAMLError) as error:
        raise RuntimeError(f"Could not load configuration file {path}: {error}") from error
    if not isinstance(data, dict):
        raise RuntimeError(f"Configuration file must contain an object: {path}")
    return data


def _read_company_config() -> dict[str, Any]:
    path = ROOT / "config" / "company_careers.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Could not load company careers configuration {path}: {error}"
        ) from error
    if not isinstance(data, dict):
        raise RuntimeError(
            "Company careers configuration must contain a JSON object."
        )
    return data


def _date_filter(value: str, label: str) -> date | None:
    value = value.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        st.sidebar.warning(f"{label} must use YYYY-MM-DD.")
        return None


def _sidebar_filters(
    jobs: list[dict[str, Any]],
) -> dict[str, Any]:
    statuses = sorted({
        str(job.get("status")).strip()
        for job in jobs
        if job.get("status")
    })
    platforms = sorted({
        str(job.get("source")).strip()
        for job in jobs
        if job.get("source")
    })
    with st.sidebar.expander("Filter jobs", expanded=False):
        title = st.text_input("Job title contains")
        company = st.text_input("Company contains")
        location = st.text_input("Location contains")
        experience = st.text_input("Experience contains")
        selected_platforms = st.multiselect("Platform", platforms)
        selected_statuses = st.multiselect("Application status", statuses)
        score_range = st.slider(
            "Match score",
            min_value=0,
            max_value=100,
            value=(0, 100),
            help="Jobs without a score remain visible until this range is narrowed.",
        )
        posted_after = _date_filter(
            st.text_input(
                "Posted after (YYYY-MM-DD)",
                help="Relative posting ages are approximated as a calendar date.",
            ),
            "Posted-after date",
        )
        posted_before = _date_filter(
            st.text_input("Posted before (YYYY-MM-DD)"),
            "Posted-before date",
        )
    return {
        "title": title,
        "company": company,
        "location": location,
        "experience": experience,
        "platform": selected_platforms,
        "status": selected_statuses,
        "minimum_score": score_range[0],
        "maximum_score": score_range[1],
        "posted_after": posted_after,
        "posted_before": posted_before,
    }


def _filtered_jobs(
    jobs: list[dict[str, Any]],
    filters: Mapping[str, Any],
) -> list[dict[str, Any]]:
    selected_platforms = filters.get("platform") or []
    selected_statuses = filters.get("status") or []
    results = filter_jobs(
        jobs,
        title=filters.get("title", ""),
        company=filters.get("company", ""),
        location=filters.get("location", ""),
        experience=filters.get("experience", ""),
        minimum_score=filters.get("minimum_score", 0),
        maximum_score=filters.get("maximum_score", 100),
        posted_after=filters.get("posted_after"),
        posted_before=filters.get("posted_before"),
    )
    if selected_platforms:
        platforms = {value.casefold() for value in selected_platforms}
        results = [
            job for job in results
            if str(job.get("source") or "").casefold() in platforms
        ]
    if selected_statuses:
        statuses = {value.casefold() for value in selected_statuses}
        results = [
            job for job in results
            if str(job.get("status") or "").casefold() in statuses
        ]
    return results


def _job_frame(jobs: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(jobs, columns=TABLE_FIELDS)
    if "match_score" in frame:
        frame["match_score"] = pd.to_numeric(
            frame["match_score"],
            errors="coerce",
        )
    return frame


def _show_jobs(jobs: list[dict[str, Any]], empty_message: str) -> None:
    if not jobs:
        st.info(empty_message)
        return
    frame = _job_frame(jobs)
    st.dataframe(
        frame,
        hide_index=True,
        width="stretch",
        column_config={
            "title": st.column_config.TextColumn("Job title", width="large"),
            "company": st.column_config.TextColumn("Company"),
            "source": st.column_config.TextColumn("Platform"),
            "match_score": st.column_config.NumberColumn(
                "Match score",
                format="%.1f%%",
            ),
            "job_url": st.column_config.LinkColumn(
                "Job listing",
                display_text="Open listing",
            ),
        },
    )


def _show_bar_chart(
    counts: Mapping[str, int],
    category_label: str,
) -> None:
    if not counts:
        st.info("No chart data is available yet.")
        return
    chart_data = pd.DataFrame({
        category_label: list(counts),
        "Jobs": list(counts.values()),
    })
    st.bar_chart(chart_data, x=category_label, y="Jobs")


def _render_dashboard(
    jobs: list[dict[str, Any]],
    minimum_score: float,
) -> None:
    metrics = dashboard_metrics(jobs, minimum_score)
    st.title("Your job search at a glance")
    st.caption(
        "Metrics reflect the selected filters and recorded local data only."
    )
    metric_labels = (
        ("total", "Jobs discovered"),
        ("new_today", "New today"),
        ("matched", "Jobs scored against profile"),
        ("above_threshold", f"At/above {minimum_score:g}%"),
        ("applied", "Applications recorded"),
        ("interviews", "Interview status"),
    )
    for row_start in (0, 3):
        columns = st.columns(3)
        for column, (key, label) in zip(
            columns,
            metric_labels[row_start:row_start + 3],
        ):
            column.metric(label, metrics[key])
    st.caption(
        "“Applications recorded” counts rows marked APPLIED; it does not "
        "verify how an application was submitted. Interview counts use "
        "stored INTERVIEW/INTERVIEWING statuses only."
    )

    left, right = st.columns(2)
    with left:
        st.subheader("Jobs by platform")
        _show_bar_chart(count_by(jobs, "source"), "Platform")
    with right:
        st.subheader("Jobs by company")
        company_counts = dict(list(count_by(jobs, "company").items())[:10])
        if company_counts:
            _show_bar_chart(company_counts, "Company")
            st.caption("Showing up to 10 companies with the most matching jobs.")
        else:
            st.info("No company data is available yet.")

    st.subheader("Match score distribution")
    distribution = score_distribution(jobs)
    if sum(distribution.values()):
        _show_bar_chart(distribution, "Match score")
    else:
        st.info("No scored jobs are available for this selection.")

    st.subheader("Recent job discoveries")
    recent = sorted(
        jobs,
        key=lambda job: str(job.get("date_found") or ""),
        reverse=True,
    )[:10]
    _show_jobs(recent, "No jobs have been discovered in the local database.")


def _render_profile(profile: dict[str, Any]) -> None:
    st.title("My Profile")
    candidate = profile.get("candidate") or {}
    if candidate.get("name"):
        st.subheader(str(candidate["name"]))
    st.subheader("Target roles")
    roles = profile.get("target_roles") or []
    st.write(", ".join(map(str, roles)) if roles else "No target roles configured.")
    st.subheader("Education")
    education = profile.get("education") or []
    st.write(", ".join(map(str, education)) if education else "No education configured.")
    st.subheader("Skills")
    skills = profile.get("skills") or {}
    if not skills:
        st.info("No skills are configured in config/profile.yaml.")
    elif isinstance(skills, dict):
        for category, values in skills.items():
            st.markdown(f"**{category.replace('_', ' ').title()}**")
            st.write(", ".join(map(str, values or [])))
    else:
        st.write(", ".join(map(str, skills)))
    st.caption("Profile values are read from the local configuration file.")


def _render_job_search(preferences: dict[str, Any]) -> None:
    st.title("Job Search")
    st.write(
        "This dashboard currently displays collected jobs; it does not start "
        "browser searches. Run a configured search from PowerShell."
    )
    commands = [
        ("Naukri", "python main.py --search-naukri", "Implemented"),
        ("Instahyre", "python main.py --search-instahyre", "Implemented"),
        ("Foundit", "python main.py --search-foundit", "Implemented"),
        ("Shine", "python main.py --search-shine", "Implemented"),
        ("Company careers", "python main.py --search-company-careers", "Implemented"),
        ("LinkedIn import", "python main.py --import-linkedin-job", "Manual import"),
    ]
    st.dataframe(
        pd.DataFrame(commands, columns=["Source", "Command", "Availability"]),
        hide_index=True,
        width="stretch",
    )
    job_search = preferences.get("job_search") or {}
    st.subheader("Configured search preferences")
    st.write("Roles:", ", ".join(map(str, job_search.get("roles") or [])) or "None")
    st.write(
        "Locations:",
        ", ".join(map(str, job_search.get("locations") or [])) or "None",
    )
    st.write(
        "Work modes:",
        ", ".join(map(str, job_search.get("work_modes") or [])) or "None",
    )
    st.info(
        "The planned one-command --run-all workflow is not part of this "
        "dashboard release. No searches or applications are launched here."
    )


def _render_company_careers(config: dict[str, Any]) -> None:
    st.title("Company Careers")
    settings = config.get("settings") or {}
    companies = config.get("companies") or []
    st.write(
        f"Configuration: `config/company_careers.json` · "
        f"enabled: {'Yes' if settings.get('enabled', True) else 'No'} · "
        f"minimum score: {settings.get('minimum_match_score', 70)}%"
    )
    if not companies:
        st.info("No company career pages are configured.")
    else:
        st.dataframe(
            pd.DataFrame(companies),
            hide_index=True,
            width="stretch",
            column_config={
                "careers_url": st.column_config.LinkColumn(
                    "Careers page",
                    display_text="Open careers page",
                ),
            },
        )
    st.code("python main.py --search-company-careers", language="powershell")
    st.caption("A configured URL does not imply that the site was crawled successfully.")


def _render_matched_jobs(
    jobs: list[dict[str, Any]],
    minimum_score: float,
) -> None:
    st.title("Matched Jobs")
    st.caption(
        "This is the project's relevance score, not an ATS score or hiring "
        "guarantee."
    )
    matches = [
        job for job in jobs
        if (score := parse_match_score(job.get("match_score"))) is not None
        and score >= minimum_score
    ]
    _show_jobs(
        matches,
        f"No jobs at or above the configured {minimum_score:g}% threshold "
        "match the selected filters.",
    )


def _render_resume_assistant(preferences: dict[str, Any]) -> None:
    st.title("Resume Assistant")
    config = preferences.get("resume_tailoring") or {}
    resume_path = ROOT / str(config.get("resume_path", "data/resume.pdf"))
    st.write("Resume tailoring:", "Enabled" if config.get("enabled") else "Disabled")
    st.write("Configured provider:", config.get("provider", "Not configured"))
    st.write("Configured resume file:", resume_path.relative_to(ROOT) if resume_path.is_relative_to(ROOT) else resume_path.name)
    st.write("Resume file present:", "Yes" if resume_path.is_file() else "No")
    st.info(
        "This page does not parse, upload, or transmit your resume. Cloud AI "
        "providers may receive resume text when you run the CLI tailoring "
        "workflow; review provider privacy terms first."
    )
    output_directory = ROOT / str(
        config.get("output_directory", "data/processed/resumes")
    )
    if output_directory.is_dir():
        drafts = sorted(
            path.relative_to(ROOT).as_posix()
            for path in output_directory.iterdir()
            if path.is_file()
        )
        st.subheader("Generated resume drafts")
        st.write(f"{len(drafts)} local draft file(s) found.")
        if drafts:
            st.dataframe(
                pd.DataFrame({"Local file": drafts}),
                hide_index=True,
                width="stretch",
            )
    else:
        st.info("No generated resume-draft folder exists yet.")


def _render_application_tracker(jobs: list[dict[str, Any]]) -> None:
    st.title("Application Tracker")
    st.write(
        "Update your local job-search records. Statuses change only when you "
        "select one and save; opening a job link does not mark it as applied."
    )
    _show_jobs(jobs, "No tracked jobs match the selected filters.")
    if jobs:
        st.subheader("Jobs by recorded status")
        status_counts = count_by(jobs, "status")
        _show_bar_chart(status_counts, "Recorded status")
    trackable_jobs = [
        job for job in jobs
        if str(job.get("job_url") or "").strip()
    ]
    if not trackable_jobs:
        return

    st.subheader("Edit a job record")
    job_by_url = {job["job_url"]: job for job in trackable_jobs}
    job_url = st.selectbox(
        "Select a job",
        list(job_by_url),
        format_func=lambda value: _tracker_job_label(job_by_url[value]),
    )
    job = job_by_url[job_url]
    current_status = str(job.get("status") or "").strip() or "Not recorded"
    st.caption(f"Currently stored status: {current_status}")

    status_labels = ["Keep existing status", *TRACKER_STATUSES]
    with st.form("application-tracker-entry-" + str(job.get("id", job_url))):
        selected_status = st.selectbox(
            "Application status",
            status_labels,
            help=(
                "The existing status is preserved unless you choose a new "
                "status and save."
            ),
        )
        application_date = st.text_input(
            "Application date (YYYY-MM-DD)",
            value=_tracker_date_value(
                job.get("application_date") or job.get("date_applied")
            ),
        )
        notes = st.text_area("Notes", value=str(job.get("notes") or ""))
        referral_contact = st.text_input(
            "Referral contact",
            value=str(job.get("referral_contact") or ""),
        )
        follow_up_date = st.text_input(
            "Follow-up date (YYYY-MM-DD)",
            value=_tracker_date_value(job.get("follow_up_date")),
        )
        interview_details = st.text_area(
            "Interview details",
            value=str(job.get("interview_details") or ""),
            help="Add interview dates, stages, contacts, or preparation notes.",
        )
        submitted = st.form_submit_button("Save tracker update")

    if submitted:
        try:
            result = save_application_tracker_entry(
                job_url,
                database_path=ROOT / "data" / "job_automation.db",
                status=(
                    TRACKER_STATUSES.get(selected_status)
                    if selected_status != "Keep existing status"
                    else None
                ),
                application_date=application_date,
                notes=notes,
                referral_contact=referral_contact,
                follow_up_date=follow_up_date,
                interview_details=interview_details,
            )
        except DashboardDataError as error:
            st.error(str(error))
        else:
            if result["changed"]:
                st.session_state["application_tracker_flash"] = (
                    f"Tracker update saved. Current status: {result['status']}."
                )
            else:
                st.session_state["application_tracker_flash"] = (
                    "No tracker changes to save."
                )
            st.rerun()

    flash = st.session_state.pop("application_tracker_flash", None)
    if flash:
        st.success(flash)

    history = load_application_tracker_history(
        job_url, ROOT / "data" / "job_automation.db"
    )
    st.subheader("Saved application history")
    if history:
        history_rows = [
            {
                "Recorded": entry["recorded_at"],
                "Status": entry["status"],
                "Change": entry["change_type"].replace("_", " ").title(),
                "Application date": entry["application_date"],
                "Notes": entry["notes"],
                "Referral contact": entry["referral_contact"],
                "Follow-up date": entry["follow_up_date"],
                "Interview details": entry["interview_details"],
            }
            for entry in history
        ]
        st.dataframe(
            pd.DataFrame(history_rows),
            hide_index=True,
            width="stretch",
        )
    else:
        st.info(
            "No dashboard-edited history is recorded for this job yet. "
            "Existing status and application-date values remain available above."
        )


def _tracker_job_label(job: dict[str, Any]) -> str:
    title = str(job.get("title") or "Untitled job")
    company = str(job.get("company") or "Unknown company")
    return f"{title} — {company}"


def _tracker_date_value(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        return text[:10]
    return text


def _render_skills_gap(
    jobs: list[dict[str, Any]],
    profile: dict[str, Any],
) -> None:
    st.title("Skills Gap Analysis")
    analysis = skills_gap_analysis(
        jobs,
        profile.get("skills") or {},
        profile.get("target_roles") or [],
    )
    st.caption(
        "Analysis uses extracted skills saved with local jobs, or the existing "
        "project skill extractor on a stored description when that field is "
        "empty. Counts describe only the selected records, not market-wide "
        "demand."
    )
    metric_columns = st.columns(3)
    metric_columns[0].metric("Jobs selected", analysis["jobs_analyzed"])
    metric_columns[1].metric(
        "Jobs with skill evidence", analysis["jobs_with_skill_data"]
    )
    metric_columns[2].metric(
        "Target-role jobs with skill evidence",
        analysis["target_role_jobs_with_skill_data"],
    )

    st.subheader("Skills in your profile")
    if analysis["candidate_skills"]:
        st.dataframe(
            pd.DataFrame(analysis["candidate_skills"]),
            hide_index=True,
            width="stretch",
        )
    else:
        st.info("No candidate skills are configured in the profile.")

    if not analysis["jobs_with_skill_data"]:
        st.info(
            "No skill evidence was found in the selected job records. "
            "Collect jobs with descriptions or extracted skills to compare "
            "job requirements."
        )
        return

    requested_skills = [
        row for row in analysis["skills"]
        if row["Jobs requesting skill"] > 0
    ]
    st.subheader("Most frequently requested skills")
    st.dataframe(
        pd.DataFrame(requested_skills),
        hide_index=True,
        width="stretch",
    )

    st.subheader("Skills missing from your profile")
    if analysis["missing_skills"]:
        st.dataframe(
            pd.DataFrame(analysis["missing_skills"]),
            hide_index=True,
            width="stretch",
        )
    else:
        st.info(
            "No requested skills are missing from the configured candidate "
            "skills."
        )

    st.subheader("Skills requested in target roles")
    if analysis["target_roles"]:
        st.caption(
            "A collected job is included when its title contains a configured "
            "target role. The table counts only matched jobs with skill data."
        )
        if analysis["target_role_skills"]:
            st.dataframe(
                pd.DataFrame(analysis["target_role_skills"]),
                hide_index=True,
                width="stretch",
            )
        else:
            st.info(
                "No selected jobs with skill evidence have titles matching "
                "the configured target roles."
            )
    else:
        st.info(
            "No target roles are configured. Add target roles in your profile "
            "to see role-specific skill frequencies."
        )

    st.subheader("Learning priorities")
    if analysis["learning_priorities"]:
        if analysis["target_roles"]:
            st.caption(
                "Ranked by frequency among collected jobs matching your "
                "target roles; ties use overall selected-job frequency. These "
                "are evidence-based priorities, not guarantees of hiring value."
            )
        else:
            st.caption(
                "No target roles are configured, so these priorities use "
                "frequency across the selected collected jobs."
            )
        st.dataframe(
            pd.DataFrame(analysis["learning_priorities"]),
            hide_index=True,
            width="stretch",
        )
    elif analysis["target_roles"] and not analysis[
        "target_role_jobs_with_skill_data"
    ]:
        st.info(
            "No role-specific learning priorities are generated without "
            "matching collected job data."
        )
    else:
        st.info(
            "No missing skills with observed job frequency are available to "
            "prioritize."
        )


def _render_settings(
    preferences: dict[str, Any],
    company_config: dict[str, Any],
) -> None:
    st.title("Settings")
    matching = preferences.get("matching") or {}
    search = preferences.get("job_search") or {}
    experience = search.get("experience") or {}
    resume = preferences.get("resume_tailoring") or {}
    st.subheader("Job matching")
    st.write("Minimum score:", f"{matching.get('minimum_score', 75)}%")
    st.write("Role weight:", matching.get("role_weight", "Not configured"))
    st.write("Skill weight:", matching.get("skill_weight", "Not configured"))
    st.subheader("Experience range")
    st.write(
        f"{experience.get('minimum', 'Not set')} to "
        f"{experience.get('maximum', 'Not set')} years"
    )
    st.subheader("Resume assistant")
    st.write("Enabled:", "Yes" if resume.get("enabled") else "No")
    st.write("Provider:", resume.get("provider", "Not configured"))
    st.write(
        "Company careers scanning:",
        "Enabled" if (company_config.get("settings") or {}).get(
            "enabled", True
        ) else "Disabled",
    )
    st.caption(
        "Sensitive API keys and browser session contents are intentionally "
        "not displayed. Edit local files in config/ to change settings."
    )


def _render_about() -> None:
    st.title("About / Contribute")
    st.markdown(
        "AI Job Search Assistant helps organize local job discovery, matching, "
        "resume preparation, and review."
    )
    repository = (
        "https://github.com/Vinodkumar-yerraballi/"
        "Naukri-Automatic-profie-updation"
    )
    for label, file_name in (
        ("README", "README.md"),
        ("Contributing", "CONTRIBUTING.md"),
        ("Roadmap", "ROADMAP.md"),
        ("Support", "SUPPORT.md"),
        ("Code of Conduct", "CODE_OF_CONDUCT.md"),
    ):
        st.link_button(label, f"{repository}/blob/main/{file_name}")
    st.info(
        "The dashboard is local-first and reads the job database and YAML/JSON "
        "configuration. Keep resumes, API keys, databases, and browser profiles "
        "private."
    )


def main() -> None:
    st.set_page_config(
        page_title="AI Job Search Assistant",
        layout="wide",
        initial_sidebar_state="auto",
    )
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.8rem; }
        [data-testid="stMetric"] {
            background: rgba(49, 51, 63, 0.04);
            border: 1px solid rgba(49, 51, 63, 0.12);
            padding: 0.9rem;
            border-radius: 0.65rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.sidebar.title("AI Job Search Assistant")
    st.sidebar.markdown(
        "Discover relevant jobs, match your skills, prepare better resumes, "
        "and manage your job search in one place."
    )
    st.sidebar.caption("Local dashboard · real saved data only")
    page = st.sidebar.radio("Navigate", NAVIGATION, label_visibility="visible")
    if st.sidebar.button("Refresh local data", use_container_width=True):
        st.rerun()

    try:
        jobs = load_jobs(ROOT / "data" / "job_automation.db")
        profile = _read_yaml(ROOT / "config" / "profile.yaml")
        preferences = _read_yaml(ROOT / "config" / "job_preferences.yaml")
        company_config = _read_company_config()
    except (DashboardDataError, RuntimeError) as error:
        st.error(str(error))
        st.stop()

    st.sidebar.caption(
        f"Local database: {len(jobs)} job row(s) · read-only"
    )
    filters = _sidebar_filters(jobs)
    selected_jobs = _filtered_jobs(jobs, filters)
    st.sidebar.caption(f"{len(selected_jobs)} job(s) match the current filters.")
    minimum_score = float(
        (preferences.get("matching") or {}).get("minimum_score", 75)
    )

    if page == "Dashboard":
        _render_dashboard(selected_jobs, minimum_score)
    elif page == "My Profile":
        _render_profile(profile)
    elif page == "Job Search":
        _render_job_search(preferences)
    elif page == "Company Careers":
        _render_company_careers(company_config)
    elif page == "Matched Jobs":
        _render_matched_jobs(selected_jobs, minimum_score)
    elif page == "Resume Assistant":
        _render_resume_assistant(preferences)
    elif page == "Application Tracker":
        _render_application_tracker(selected_jobs)
    elif page == "Skills Gap Analysis":
        _render_skills_gap(selected_jobs, profile)
    elif page == "Settings":
        _render_settings(preferences, company_config)
    else:
        _render_about()


if __name__ == "__main__":
    main()
