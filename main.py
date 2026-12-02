import argparse
import hashlib
import json
import logging
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

import yaml

from playwright.sync_api import Error as PlaywrightError

from src.ingestion.naukri_browser import NaukriBrowser
from src.ingestion.instahyre_browser import InstahyreBrowser
from src.ingestion.foundit_job_search import FounditJobSearch
from src.ingestion.linkedin_job_assistant import (
    format_outreach_drafts,
    validate_linkedin_job_url,
)
from src.ingestion.shine_job_search import ShineJobSearch
from src.ingestion.company_careers import (
    CompanyCareersScraper,
    matches_country,
    matches_search_keywords,
    score_passes_threshold,
)
from src.ingestion.job_collector import JobCollector
from src.matching.job_evaluator import JobEvaluator
from src.extraction.jd_extractor import JDExtractor
from src.database.job_repository import JobRepository
from src.config.config_manager import ConfigManager
from src.profile.profile_updater import ProfileManager
from src.application.application_workflow import ApplicationWorkflow
from src.application.application_tracker import ApplicationTracker
from src.application.review_queue import ReviewQueue
from src.application.captcha_handler import CaptchaHandler
from src.notification.notifier import Notifier
from src.application.permission import PermissionManager
from src.profile.resume_tailoring import ResumeTailoringService
from src.profile.naukri_resume_uploader import NaukriResumeUploader
from src.profile.resume_file_picker import select_resume_pdf
from src.profile.platform_resume_uploader import (
    CandidatePlatformBrowser,
    PlatformProfileUpdater,
    PlatformResumeUploader,
)
from src.profile.resume_profile_proposal import ResumeProfileProposal
from src.profile.profile_text_proposal import ProfileTextProposal
from src.pipelines.daily_scheduler import run_daily
from src.matching.freshness_matcher import FreshnessMatcher
from src.matching.location_matcher import LocationMatcher
from scripts.daily_job_report import write_headless_review_report
from scripts.export_jobs_excel import export_jobs
from src.reporting import export_company_careers_report


def _select_search_queries(
    roles: list[str],
    locations: list[str],
    max_searches: int,
    day_offset: int,
) -> list[tuple[str, str]]:
    """Prioritize searching every role, then expand location coverage."""
    selected_queries = []
    selected_set = set()

    for location_round in range(len(locations)):
        for role_index, role in enumerate(roles):
            location_index = (
                day_offset + role_index + location_round
            ) % len(locations)
            query = (role, locations[location_index])
            if query not in selected_set:
                selected_queries.append(query)
                selected_set.add(query)
            if len(selected_queries) >= max_searches:
                return selected_queries

    return selected_queries


def generate_profile_text(platform: str) -> None:
    """Create reviewable daily headline/About proposals."""
    config_manager = ConfigManager()
    text_config = config_manager.get_profile_text_config()
    if not text_config.get("enabled", False):
        raise RuntimeError(
            "Daily profile-text generation is disabled in "
            "config/job_preferences.yaml."
        )

    profile_configs = {
        "naukri": config_manager.get_naukri_profile_config(),
        **config_manager.get_resume_platform_configs(),
        "linkedin": {},
        "instahyre": {
            "resume_path": config_manager.get_resume_tailoring_config().get(
                "resume_path",
                "data/resume.pdf",
            )
        },
    }
    prompt_configs = text_config.get("platforms", {})
    selected_platforms = (
        list(prompt_configs)
        if platform == "all"
        else [platform]
    )
    unknown_platforms = set(selected_platforms).difference(profile_configs)
    if unknown_platforms:
        raise ValueError(
            "Unsupported profile-text platform(s): "
            + ", ".join(sorted(unknown_platforms))
        )

    tailoring_config = config_manager.get_resume_tailoring_config()
    for selected_platform in selected_platforms:
        platform_prompts = prompt_configs.get(selected_platform, {})
        if not platform_prompts.get("enabled", True):
            if platform == "all":
                print(
                    f"Skipping disabled profile-text generation for "
                    f"{selected_platform.title()}."
                )
                continue
            raise RuntimeError(
                f"Profile-text generation is disabled for "
                f"{selected_platform.title()}."
            )

        resume_path = profile_configs[selected_platform].get(
            "resume_path",
            tailoring_config.get("resume_path", "data/resume.pdf"),
        )
        service_config = dict(tailoring_config)
        service_config["resume_path"] = resume_path
        ai_service = ResumeTailoringService.from_config(service_config)
        if not ai_service:
            raise RuntimeError(
                "Resume tailoring must be enabled to generate "
                "profile-text proposals."
            )

        proposal_config = ProfileTextProposal(
            ai_service,
            text_config.get(
                "history_file",
                "data/profile_text_history.json",
            ),
        )
        output_path = proposal_config.generate(
            selected_platform,
            platform_prompts,
            text_config.get(
                "output_directory",
                "data/processed/profile_text",
            ),
        )
        print(
            f"{selected_platform.title()} profile text proposal ready "
            f"for review: {output_path}"
        )


def run_linkedin_job_import() -> None:
    """Score a user-copied LinkedIn listing and create manual-review drafts."""
    job_url = validate_linkedin_job_url(
        input("Paste the LinkedIn job URL: ")
    )
    title = input("Job title: ").strip()
    company = input("Company: ").strip()
    location = input("Location (optional): ").strip()
    experience = input("Experience requirement (optional): ").strip()
    if not title or not company:
        raise ValueError("A job title and company are required.")

    print(
        "Paste the complete job description. Enter END on its own line "
        "when finished:"
    )
    description_lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        description_lines.append(line)
    description = "\n".join(description_lines).strip()
    if len(description) < 100:
        raise ValueError(
            "The pasted job description is too short to evaluate reliably."
        )

    config_manager = ConfigManager()
    search_config = config_manager.get_job_search_config()
    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    experience_config = search_config.get("experience", {})
    evaluator = JobEvaluator(
        candidate_skills=profile_manager.get_all_skills(),
        target_roles=profile_manager.get_target_roles(),
        preferred_locations=search_config.get("locations", []),
        preferred_work_modes=search_config.get("work_modes", []),
        candidate_min_experience=experience_config.get("minimum", 0),
        candidate_max_experience=experience_config.get("maximum", 2),
        candidate_education=profile_manager.get_education(),
    )
    collector = JobCollector(
        evaluator=evaluator,
        repository=JobRepository(),
        allow_unknown_experience=True,
    )
    result = collector.process_job(
        job_description=description,
        job_url=job_url,
        source="LinkedIn",
        job_metadata={
            "title": title,
            "company": company,
            "location": location,
            "experience": experience,
        },
    )
    if result.get("skipped"):
        print(
            f"LinkedIn listing was not added: {result.get('skip_reason')}."
        )
        return

    job_id = hashlib.sha256(job_url.encode("utf-8")).hexdigest()[:12]
    output_path = (
        Path("data/processed/linkedin_outreach")
        / f"{datetime.now().strftime('%Y-%m-%d')}_{job_id}.txt"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        f"Job: {title} at {company}\n"
        f"URL: {job_url}\n\n"
        f"Job description:\n{description}\n\n"
        f"{format_outreach_drafts(title, company)}",
        encoding="utf-8",
    )
    print(f"LinkedIn job was scored and saved to the local job database.")
    print(f"Review hiring-manager/referral drafts: {output_path}")
    print("No LinkedIn profile fields or messages were submitted.")
    print(f"Excel tracker: {export_jobs()}")


def _configure_company_careers_logger(log_path):
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("company_careers")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(
        getattr(handler, "baseFilename", None)
        == str(log_path.resolve())
        for handler in logger.handlers
    ):
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(message)s"
        ))
        logger.addHandler(handler)
    return logger


def run_company_careers_search() -> None:
    """Search configured public career pages and export scored postings."""
    config_path = Path("config/company_careers.json")
    try:
        careers_config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Could not load company careers configuration: {config_path}"
        ) from error
    if not isinstance(careers_config, dict):
        raise ValueError(
            "The company careers configuration must contain a JSON object."
        )

    settings = careers_config.get("settings", {})
    companies = careers_config.get("companies", [])
    if not isinstance(settings, dict):
        raise ValueError("The company careers settings must be an object.")
    if not isinstance(companies, list) or any(
        not isinstance(company, dict) for company in companies
    ):
        raise ValueError("The companies setting must be a list of objects.")
    if not isinstance(settings.get("enabled", True), bool):
        raise ValueError("settings.enabled must be true or false.")
    if not settings.get("enabled", True):
        raise RuntimeError(
            "Company careers search is disabled in config/company_careers.json."
        )
    if not isinstance(settings.get("javascript_fallback", True), bool):
        raise ValueError("javascript_fallback must be true or false.")
    if any(
        not isinstance(company.get("enabled", True), bool)
        for company in companies
    ):
        raise ValueError("Each companies[].enabled value must be true or false.")

    try:
        minimum_score = float(settings.get("minimum_match_score", 70))
        request_delay = float(settings.get("request_delay_seconds", 3))
        max_pages = int(settings.get("max_pages_per_company", 10))
        max_jobs = int(settings.get("max_jobs_per_company", 50))
        timeout = int(settings.get("timeout_seconds", 20))
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Company careers score, delay, page/job limits, and timeout "
            "must be numeric."
        ) from error
    if not 0 <= minimum_score <= 100:
        raise ValueError("minimum_match_score must be from 0 to 100.")
    if request_delay < 0:
        raise ValueError("request_delay_seconds cannot be negative.")
    if min(max_pages, max_jobs, timeout) < 1:
        raise ValueError(
            "max_pages_per_company, max_jobs_per_company, and timeout_seconds "
            "must be positive."
        )
    include_equal_score = settings.get("include_equal_score", False)
    if not isinstance(include_equal_score, bool):
        raise ValueError("include_equal_score must be true or false.")

    logger = _configure_company_careers_logger(
        settings.get("log_path", "data/company_careers.log")
    )
    enabled_companies = [
        company for company in companies
        if company.get("enabled", True)
    ]
    if not enabled_companies:
        raise RuntimeError(
            "Add an enabled company and careers_url to "
            "config/company_careers.json, then rerun this command."
        )

    search_config = ConfigManager().get_job_search_config()
    experience_config = search_config.get("experience", {})
    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    evaluator = JobEvaluator(
        candidate_skills=profile_manager.get_all_skills(),
        target_roles=profile_manager.get_target_roles(),
        preferred_locations=search_config.get("locations", []),
        preferred_work_modes=search_config.get("work_modes", []),
        candidate_min_experience=experience_config.get("minimum", 0),
        candidate_max_experience=experience_config.get("maximum", 2),
        candidate_education=profile_manager.get_education(),
    )

    repository = JobRepository()
    seed_jobs_by_company = {}
    seed_jobs_file = settings.get("seed_jobs_file")
    if seed_jobs_file:
        seed_path = Path(seed_jobs_file)
        try:
            seed_rows = json.loads(seed_path.read_text(encoding="utf-8"))
            if not isinstance(seed_rows, list):
                raise ValueError("Seed job data must be a JSON list.")
        except (OSError, json.JSONDecodeError, ValueError) as error:
            logger.warning(
                "Could not load optional seed job file %s: %s. "
                "Configured careers pages will still be crawled.",
                seed_path,
                error,
            )
            seed_rows = []
        for seed in seed_rows:
            if not isinstance(seed, dict):
                logger.warning(
                    "Ignoring a non-object record in seed job file %s.",
                    seed_path,
                )
                continue
            company_key = str(seed.get("company", "")).strip().casefold()
            if company_key:
                seed_jobs_by_company.setdefault(company_key, []).append(seed)

    scraper = CompanyCareersScraper(
        request_delay_seconds=request_delay,
        max_pages_per_company=max_pages,
        max_jobs_per_company=max_jobs,
        timeout_seconds=timeout,
        enable_playwright=settings.get("javascript_fallback", True),
    )
    scraped_at = datetime.now().astimezone().isoformat(timespec="seconds")
    all_jobs_by_url = {}
    company_results = []
    job_errors = []
    page_checks = []

    try:
        for company_config in enabled_companies:
            company_name = str(company_config.get("company") or "").strip()
            careers_url = str(company_config.get("careers_url") or "").strip()
            keywords = company_config.get("search_keywords", [])
            country = str(company_config.get("country") or "").strip()
            if (
                not company_name
                or not careers_url
                or not isinstance(keywords, list)
                or any(not isinstance(keyword, str) for keyword in keywords)
            ):
                message = (
                    "Each enabled company needs a name, careers_url, and "
                    "a list of string search_keywords."
                )
                logger.error("%s: %s", company_name or careers_url, message)
                company_results.append({
                    "company": company_name or "Unspecified company",
                    "careers_url": careers_url,
                    "country": country,
                    "status": "Failed",
                    "details": message,
                    "checked_at": scraped_at,
                })
                continue

            logger.info(
                "Starting careers crawl for %s (%s).",
                company_name,
                careers_url,
            )
            company_jobs_by_url = {}
            company_errors = []
            company_page_checks = []
            pages_visited = 0
            try:
                page_jobs, pages_visited = scraper.scrape_company(
                    company_name,
                    careers_url,
                )
                company_page_checks.extend(scraper.page_checks)
                for job in page_jobs:
                    company_jobs_by_url[job["job_url"]] = job
            except Exception as error:
                company_errors.append({
                    "company": company_name,
                    "job_url": careers_url,
                    "error": f"{type(error).__name__}: {error}",
                })
                logger.exception(
                    "Careers-page crawl failed for %s.", company_name
                )

            seed_rows = seed_jobs_by_company.get(
                company_name.casefold(),
                [],
            )[:max_jobs]
            if seed_rows:
                try:
                    seeded_jobs, seed_pages, seed_errors = (
                        scraper.scrape_job_urls(company_name, seed_rows)
                    )
                    pages_visited += seed_pages
                    company_page_checks.extend(scraper.page_checks)
                    company_errors.extend(seed_errors)
                    for job in seeded_jobs:
                        company_jobs_by_url.setdefault(job["job_url"], job)
                except Exception as error:
                    company_errors.append({
                        "company": company_name,
                        "job_url": careers_url,
                        "error": f"{type(error).__name__}: {error}",
                    })
                    logger.exception(
                        "Seed job processing failed for %s.", company_name
                    )

            company_jobs = []
            location_excluded = 0
            keyword_excluded = 0
            for scraped_job in company_jobs_by_url.values():
                if not matches_search_keywords(scraped_job, keywords):
                    keyword_excluded += 1
                    continue
                description = scraped_job.get("description", "")
                extracted = JDExtractor(description).extract_all()
                job = {
                    **extracted,
                    **scraped_job,
                    "skills": list(dict.fromkeys(
                        extracted.get("skills", [])
                        + scraped_job.get("skills", [])
                    )),
                }
                if str(job.get("experience") or "").strip().casefold() in {
                    "",
                    "none",
                    "not specified",
                    "unknown",
                    "n/a",
                }:
                    job["experience"] = extracted.get(
                        "experience",
                        "Not specified",
                    )
                evaluation = evaluator.evaluate(job)
                skill_match = evaluation["skill_match"]
                location_match = evaluation["location_match"]
                role_match = evaluation["role_match"]
                experience_match = evaluation["experience_match"]
                education_match = evaluation["education_match"]
                if country:
                    location_is_relevant = matches_country(
                        job.get("location"),
                        country,
                    )
                else:
                    location_is_relevant = (
                        location_match["match"]
                        and LocationMatcher.is_india_location(
                            job.get("location", "")
                        )
                    )
                if not location_is_relevant:
                    location_excluded += 1
                    continue
                job.update({
                    "match_score": evaluation["final_score"],
                    "score_category": evaluation["score_category"],
                    "role_match": role_match["match"],
                    "matched_target_role": role_match["matched_role"],
                    "experience_match": experience_match["match"],
                    "location_preference_match": location_match["match"],
                    "matched_location_preference": (
                        location_match["matched_location"]
                    ),
                    "education_match": education_match["match"],
                    "education_match_score": education_match["score"],
                    "matched_education": (
                        education_match["matched_qualifications"]
                    ),
                    "required_education": (
                        education_match["job_requirements"]
                    ),
                    "freshness_score": evaluation["freshness_score"],
                    "score_breakdown": evaluation["score_breakdown"],
                    "matching_reasons": evaluation["matching_reasons"],
                    "matched_location": (
                        location_match["matched_location"]
                        or country
                    ),
                    "matching_skills": skill_match["matched_skills"],
                    "missing_skills": skill_match["missing_skills"],
                    "scraped_at": scraped_at,
                    "checked_at": scraped_job.get("checked_at", scraped_at),
                })
                try:
                    job["source"] = "Company Careers"
                    if repository.job_exists(job["job_url"]):
                        repository.update_job(job)
                    else:
                        repository.add_job(job)
                except Exception as error:
                    company_errors.append({
                        "company": company_name,
                        "job_url": job["job_url"],
                        "error": (
                            "Could not store discovered job locally: "
                            f"{type(error).__name__}: {error}"
                        ),
                    })
                    logger.exception(
                        "Could not store company-careers job %s locally.",
                        job["job_url"],
                    )
                company_jobs.append(job)
                all_jobs_by_url.setdefault(job["job_url"], job)

            for check in company_page_checks:
                page_checks.append(check)
                if check["status"] == "Failed":
                    company_errors.append({
                        "company": company_name,
                        "job_url": check["url"],
                        "error": check["error"],
                        "checked_at": check["checked_at"],
                    })
            unique_errors = []
            seen_errors = set()
            for error in company_errors:
                error_key = (
                    error.get("company"),
                    error.get("job_url"),
                    error.get("error"),
                )
                if error_key not in seen_errors:
                    seen_errors.add(error_key)
                    unique_errors.append(error)
            company_errors = unique_errors
            job_errors.extend(company_errors)

            if company_errors:
                status = "Partial" if company_jobs else "Failed"
            elif not company_jobs and keyword_excluded:
                status = "No keyword matches"
            elif not company_jobs and location_excluded:
                status = "No location matches"
            elif not company_jobs:
                status = "No jobs found"
            else:
                status = "Complete"
            detail_parts = []
            if company_errors:
                detail_parts.append(
                    f"{len(company_errors)} page or job error(s); see "
                    "Scrape Errors."
                )
            if keyword_excluded:
                detail_parts.append(
                    f"{keyword_excluded} posting(s) did not match the "
                    "configured search keywords."
                )
            if location_excluded:
                detail_parts.append(
                    f"Excluded {location_excluded} posting(s) outside the "
                    "configured country or preferred locations."
                )
            details = " ".join(detail_parts)

            company_result = {
                "company": company_name,
                "careers_url": careers_url,
                "country": country,
                "status": status,
                "pages_visited": pages_visited,
                "jobs_found": len(company_jobs_by_url),
                "preferred_location_jobs": len(company_jobs),
                "matched_jobs": sum(
                    score_passes_threshold(
                        job.get("match_score"),
                        minimum_score,
                        include_equal_score,
                    )
                    for job in company_jobs
                ),
                "checked_at": (
                    company_page_checks[-1]["checked_at"]
                    if company_page_checks
                    else scraped_at
                ),
                "ats_platforms": ", ".join(sorted({
                    str(job.get("ats_platform") or "Company careers page")
                    for job in company_jobs_by_url.values()
                } | {
                    str(check.get("ats_platform") or "")
                    for check in company_page_checks
                    if check.get("ats_platform")
                })),
                "details": details,
            }
            company_results.append(company_result)
            logger.info(
                "%s complete: %s checked page(s), %s job(s), %s relevant, "
                "%s status.",
                company_name,
                pages_visited,
                len(company_jobs_by_url),
                len(company_jobs),
                status,
            )
            print(
                f"{company_name}: {len(company_jobs_by_url)} jobs discovered, "
                f"{company_result['matched_jobs']} "
                f"{'at/above' if include_equal_score else 'above'} "
                f"threshold, {status}."
            )
    finally:
        scraper.close()

    output_path = export_company_careers_report(
        list(all_jobs_by_url.values()),
        company_results,
        minimum_score=minimum_score,
        include_equal_score=include_equal_score,
        output_path=settings.get(
            "output_path",
            "data/reports/company_careers_jobs.xlsx",
        ),
        job_errors=job_errors,
        page_checks=page_checks,
    )
    print(f"Review the separate company careers workbook: {output_path}")


def apply_profile_text(platform: str) -> None:
    """Apply a reviewed profile-text proposal after interactive confirmation."""
    if platform != "naukri":
        raise RuntimeError(
            f"Automatic profile-text application is not implemented for "
            f"{platform.title()}. Review and copy its proposal manually."
        )

    text_config = ConfigManager().get_profile_text_config()
    proposal_directory = Path(
        text_config.get(
            "output_directory",
            "data/processed/profile_text",
        )
    )
    proposal_files = sorted(
        proposal_directory.glob("naukri_????-??-??.json"),
        reverse=True,
    )
    if not proposal_files:
        raise FileNotFoundError(
            "No Naukri profile-text proposal was found. Generate one with "
            "`python main.py --generate-profile-text naukri` first."
        )

    proposal_path = proposal_files[0]
    try:
        proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Could not read Naukri profile-text proposal: {proposal_path}"
        ) from error
    if (
        not isinstance(proposal, dict)
        or proposal.get("platform") != "naukri"
        or not isinstance(proposal.get("headline"), str)
        or not proposal["headline"].strip()
    ):
        raise ValueError(
            f"Naukri profile-text proposal has no valid headline: "
            f"{proposal_path}"
        )
    if proposal.get("applied") is True:
        print(f"This proposal is already marked applied: {proposal_path}")
        return

    headline = proposal["headline"].strip()
    print(
        f"\nNaukri headline proposal ({proposal.get('created_on', 'unknown date')}):\n"
        f"{headline}\n\n"
        "Only the Naukri resume headline will be updated. The About text "
        "will not be changed by this command."
    )
    confirmation = input(
        "Type APPLY to update this headline on your signed-in Naukri "
        "profile: "
    )
    if confirmation.strip() != "APPLY":
        print("No profile changes were made.")
        return

    config_manager = ConfigManager()
    profile_config = config_manager.get_naukri_profile_config()
    browser = NaukriBrowser(headless=False)
    try:
        browser.start_persistent(
            profile_config.get(
                "browser_profile_directory",
                "data/naukri_browser_profile",
            )
        )
        changed_fields = browser.update_profile_fields(
            {
                "sections": ["headline"],
                "data": {"headline": headline},
            }
        )
    finally:
        browser.close()

    proposal["applied"] = True
    proposal["applied_at"] = date.today().isoformat()
    proposal["applied_fields"] = changed_fields or ["headline (already current)"]
    ProfileTextProposal.save(proposal, proposal_path)
    if changed_fields:
        print(f"Naukri headline updated. Proposal recorded: {proposal_path}")
    else:
        print(
            "Naukri already had this headline. Proposal recorded as applied: "
            f"{proposal_path}"
        )


def _confirm_profile_proposal(
    platform: str,
    proposal_path: Path,
    proposal: dict,
) -> bool:
    print(f"\nReview this {platform.title()} profile proposal:")
    print(json.dumps(proposal.get("data", {}), indent=2, ensure_ascii=True))
    print(f"\nProposal file: {proposal_path}")
    if input(
        f"Type APPLY to update the supported {platform.title()} fields: "
    ).strip() != "APPLY":
        print("Profile fields were not changed.")
        return False
    return True


def _create_or_load_profile_proposal(
    resume_tailoring,
    sections: list[str],
    proposal_path: Path,
    force: bool = False,
) -> dict:
    resume_path = Path(resume_tailoring.resume_path)
    if not resume_path.is_file():
        raise FileNotFoundError(f"Resume file not found: {resume_path}")
    digest = hashlib.sha256(resume_path.read_bytes()).hexdigest()

    if proposal_path.is_file() and not force:
        try:
            proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Could not read profile proposal: {proposal_path}"
            ) from error
        if (
            isinstance(proposal, dict)
            and proposal.get("source_resume_sha256") == digest
            and isinstance(proposal.get("sections"), list)
            and set(proposal.get("sections", [])) == set(sections)
        ):
            return proposal

    proposal_builder = ResumeProfileProposal(resume_tailoring)
    proposal = proposal_builder.create(sections, review_required=True)
    proposal_builder.save(proposal, proposal_path)
    return proposal


def _record_profile_proposal_applied(
    proposal: dict,
    proposal_path: Path,
    updated_fields: list[str],
) -> None:
    proposal["applied"] = True
    proposal["applied_at"] = date.today().isoformat()
    proposal["applied_fields"] = updated_fields or ["already current"]
    ResumeProfileProposal.save(proposal, proposal_path)


def run_instahyre_search(headless: bool = False) -> None:
    """Search Instahyre listings and place matches in the local review queue."""
    config_manager = ConfigManager()
    search_config = config_manager.get_job_search_config()
    roles = search_config.get("roles", [])
    locations = search_config.get("locations", [])
    if not roles or not locations:
        raise ValueError(
            "Configure at least one job-search role and location before "
            "searching Instahyre."
        )

    max_searches = max(
        1,
        int(
            search_config.get(
                "max_searches_per_run",
                len(roles) * len(locations),
            )
        ),
    )
    queries = _select_search_queries(
        roles,
        locations,
        max_searches,
        day_offset=date.today().toordinal(),
    )
    max_jobs = max(1, int(search_config.get("max_jobs_per_run", 20)))
    posted_within_hours = int(
        search_config.get("posted_within_hours", 24)
    )
    freshness_matcher = FreshnessMatcher()

    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    experience_config = search_config.get("experience", {})
    evaluator = JobEvaluator(
        candidate_skills=profile_manager.get_all_skills(),
        target_roles=profile_manager.get_target_roles(),
        preferred_locations=locations,
        preferred_work_modes=search_config.get("work_modes", []),
        candidate_min_experience=experience_config.get("minimum", 0),
        candidate_max_experience=experience_config.get("maximum", 2),
        candidate_education=profile_manager.get_education(),
    )
    repository = JobRepository()
    collector = JobCollector(
        evaluator=evaluator,
        repository=repository,
        allow_unknown_experience=True,
    )
    browser = InstahyreBrowser(headless=headless)
    jobs_by_url = {}

    try:
        browser.start()
        for index, (role, location) in enumerate(queries, start=1):
            print(
                f"\nInstahyre search {index}/{len(queries)}: "
                f"{role} in {location}"
            )
            for job in browser.search_jobs(role, location):
                age_hours = freshness_matcher.age_hours(
                    job.get("posted", "")
                )
                if (
                    age_hours is not None
                    and age_hours > posted_within_hours
                ):
                    continue
                freshness_window = freshness_matcher.best_window(
                    job.get("posted", ""),
                    [1, 6, posted_within_hours],
                )
                if freshness_window is not None:
                    job["freshness_window_hours"] = freshness_window
                jobs_by_url.setdefault(job["job_url"], job)

        jobs = list(jobs_by_url.values())
        jobs.sort(
            key=lambda job: FreshnessMatcher.ordering_key(
                job.get("posted", "")
            )
        )
        jobs = jobs[:max_jobs]
        print(f"\nUnique Instahyre listings found: {len(jobs)}")
        inserted = updated = skipped = 0
        for job in jobs:
            result = collector.process_job(
                job_description=job["description"],
                job_url=job["job_url"],
                source="Instahyre",
                job_metadata=job,
            )
            inserted += bool(result["inserted"])
            updated += bool(result["updated"])
            skipped += bool(result.get("skipped"))
        print(
            "Instahyre search complete. "
            f"Added: {inserted}; refreshed: {updated}; "
            f"skipped by experience filter: {skipped}. "
            "No applications were submitted."
        )
    finally:
        browser.close()


def run_foundit_search(headless: bool = False) -> None:
    """Search public Foundit listings and store preferred-location matches."""
    config_manager = ConfigManager()
    search_config = config_manager.get_job_search_config()
    roles = search_config.get("roles", [])
    locations = search_config.get("locations", [])
    if not roles or not locations:
        raise ValueError(
            "Configure at least one job-search role and location before "
            "searching Foundit."
        )

    max_searches = max(
        1,
        int(
            search_config.get(
                "max_searches_per_run",
                len(roles) * len(locations),
            )
        ),
    )
    queries = _select_search_queries(
        roles,
        locations,
        max_searches,
        day_offset=date.today().toordinal(),
    )
    max_jobs = max(1, int(search_config.get("max_jobs_per_run", 20)))
    posted_within_hours = int(
        search_config.get("posted_within_hours", 24)
    )
    freshness_matcher = FreshnessMatcher()
    location_matcher = LocationMatcher(
        locations,
        search_config.get("work_modes", []),
    )

    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    experience_config = search_config.get("experience", {})
    evaluator = JobEvaluator(
        candidate_skills=profile_manager.get_all_skills(),
        target_roles=profile_manager.get_target_roles(),
        preferred_locations=locations,
        preferred_work_modes=search_config.get("work_modes", []),
        candidate_min_experience=experience_config.get("minimum", 0),
        candidate_max_experience=experience_config.get("maximum", 2),
        candidate_education=profile_manager.get_education(),
    )
    repository = JobRepository()
    collector = JobCollector(
        evaluator=evaluator,
        repository=repository,
        allow_unknown_experience=True,
    )
    browser = FounditJobSearch(headless=headless)

    try:
        browser.start()
        jobs_by_url = {}
        for index, (role, location) in enumerate(queries, start=1):
            remaining = max_jobs - len(jobs_by_url)
            if remaining <= 0:
                break
            print(
                f"\nFoundit search {index}/{len(queries)}: "
                f"{role} in {location}"
            )
            for job in browser.search_jobs(
                role,
                location,
                posted_within_hours,
                max_results=remaining,
            ):
                posted = job.get("posted", "")
                age_hours = freshness_matcher.age_hours(posted)
                if (
                    age_hours is not None
                    and age_hours > posted_within_hours
                ):
                    continue
                job_location = job.get("location", "")
                if (
                    not LocationMatcher.is_india_location(job_location)
                    or not location_matcher.match_location(job_location)
                ):
                    print(
                        "Skipping Foundit listing outside India or the "
                        f"configured locations: {job.get('title', '')} "
                        f"({job_location or 'location unavailable'})."
                    )
                    continue
                freshness_window = freshness_matcher.best_window(
                    posted,
                    [1, 6, posted_within_hours],
                )
                if freshness_window is not None:
                    job["freshness_window_hours"] = freshness_window
                jobs_by_url.setdefault(job["job_url"], job)

        jobs = list(jobs_by_url.values())
        jobs.sort(
            key=lambda job: freshness_matcher.ordering_key(
                job.get("posted", "")
            )
        )
        jobs = jobs[:max_jobs]
        print(f"\nUnique Foundit listings found: {len(jobs)}")
        inserted = updated = skipped = 0
        for job in jobs:
            result = collector.process_job(
                job_description=job["description"],
                job_url=job["job_url"],
                source="Foundit",
                job_metadata=job,
            )
            inserted += bool(result["inserted"])
            updated += bool(result["updated"])
            skipped += bool(result.get("skipped"))
        print(
            "Foundit search complete. "
            f"Added: {inserted}; refreshed: {updated}; "
            f"skipped by experience filter: {skipped}. "
            "No applications were submitted."
        )
    finally:
        browser.close()


def run_shine_search(
    headless: bool = False,
    allow_upload: bool = False,
) -> None:
    """Search fresh Shine listings, score them, and draft only eligible JDs."""
    config_manager = ConfigManager()
    search_config = config_manager.get_job_search_config()
    roles = search_config.get("roles", [])
    locations = search_config.get("locations", [])
    if not roles or not locations:
        raise ValueError(
            "Configure at least one job-search role and location before "
            "searching Shine."
        )

    max_searches = max(
        1,
        int(
            search_config.get(
                "max_searches_per_run",
                len(roles) * len(locations),
            )
        ),
    )
    queries = _select_search_queries(
        roles,
        locations,
        max_searches,
        day_offset=date.today().toordinal(),
    )
    max_jobs = max(1, int(search_config.get("max_jobs_per_run", 20)))
    posted_within_hours = int(
        search_config.get("posted_within_hours", 24)
    )

    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    experience_config = search_config.get("experience", {})
    evaluator = JobEvaluator(
        candidate_skills=profile_manager.get_all_skills(),
        target_roles=profile_manager.get_target_roles(),
        preferred_locations=locations,
        preferred_work_modes=search_config.get("work_modes", []),
        candidate_min_experience=experience_config.get("minimum", 0),
        candidate_max_experience=experience_config.get("maximum", 2),
        candidate_education=profile_manager.get_education(),
    )
    repository = JobRepository()
    collector = JobCollector(
        evaluator=evaluator,
        repository=repository,
        allow_unknown_experience=True,
    )
    browser = ShineJobSearch(headless=headless)
    tailoring_config = config_manager.get_resume_tailoring_config()
    resume_tailoring = ResumeTailoringService.from_config(tailoring_config)
    minimum_score = config_manager.get_minimum_score()
    best_resume_draft = None
    best_resume_score = None

    try:
        browser.start()
        jobs_by_url = {}
        for index, (role, location) in enumerate(queries, start=1):
            print(
                f"\nShine search {index}/{len(queries)}: "
                f"{role} in {location}"
            )
            for job in browser.search_jobs(
                role,
                location,
                posted_within_hours,
                max_results=max_jobs - len(jobs_by_url),
            ):
                jobs_by_url.setdefault(job["job_url"], job)
                if len(jobs_by_url) >= max_jobs:
                    break
            if len(jobs_by_url) >= max_jobs:
                break

        jobs = list(jobs_by_url.values())[:max_jobs]
        print(f"\nUnique fresh Shine listings with full descriptions: {len(jobs)}")
        inserted = updated = skipped = drafted = 0
        for job in jobs:
            result = collector.process_job(
                job_description=job["description"],
                job_url=job["job_url"],
                source="Shine",
                job_metadata=job,
            )
            inserted += bool(result.get("inserted"))
            updated += bool(result.get("updated"))
            if result.get("skipped") or result.get("evaluation") is None:
                skipped += 1
                print(
                    f"Skipped {job.get('title', 'Unknown')}: "
                    f"{result.get('skip_reason', 'job could not be scored')}."
                )
                continue

            match_score = result["evaluation"]["final_score"]
            print(
                f"{job.get('title', 'Unknown')} — resume match score: "
                f"{match_score:.1f}%"
            )
            if (
                match_score >= minimum_score
                and job.get("description_is_complete")
                and resume_tailoring
            ):
                try:
                    draft_path = resume_tailoring.create_draft(
                        result["job"]
                    )
                except (OSError, RuntimeError, ValueError) as error:
                    print(
                        "Resume draft failed for "
                        f"{job.get('title', 'Unknown')}: "
                        f"{type(error).__name__}: {error}"
                    )
                else:
                    drafted += 1
                    print(f"Tailored resume draft saved: {draft_path}")
                    if (
                        best_resume_draft is None
                        or match_score > best_resume_score
                    ):
                        best_resume_draft = draft_path
                        best_resume_score = match_score

        # Auto-upload the best-matching tailored resume to enabled profiles
        # so the freshest, highest-scoring job's resume is pushed out.
        if best_resume_draft and allow_upload:
            print(
                f"\nUploading the best-matching tailored resume "
                f"(match score: {best_resume_score:.1f}%) to enabled "
                "profiles."
            )
            upload_failures = upload_resume_to_enabled_profiles(
                str(best_resume_draft),
                config_manager.get_naukri_profile_config(),
                config_manager.get_resume_platform_configs(),
                playwright=None,
                headless=False,
            )
            for failure in upload_failures:
                print(f"\n{failure}")

        print(
            "Shine search complete. "
            f"Added: {inserted}; refreshed: {updated}; "
            f"skipped: {skipped}; tailored resume drafts: {drafted}. "
            f"Drafts require a resume match score of at least "
            f"{minimum_score:g}%. No applications were submitted."
        )
    finally:
        browser.close()


RUN_ALL_SOURCES = (
    "naukri",
    "instahyre",
    "foundit",
    "shine",
    "company_careers",
)


def _write_config_if_missing(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(content)
    except FileExistsError:
        print(f"Preserving existing configuration: {path}")
        return False
    print(f"Created configuration: {path}")
    return True


def run_setup(config_dir: Path | str = Path("config")) -> None:
    """Create missing first-run configuration without overwriting user files."""
    config_dir = Path(config_dir)
    profile_path = config_dir / "profile.yaml"
    preferences_path = config_dir / "job_preferences.yaml"
    sources_path = config_dir / "job_sources.json"
    careers_path = config_dir / "company_careers.json"

    if not profile_path.exists():
        name = input("Your name (optional): ").strip()
        roles_input = input(
            "Target roles, comma-separated "
            "[Data Analyst, Data Scientist]: "
        ).strip()
        skills_input = input(
            "Your skills, comma-separated (optional): "
        ).strip()
        education_input = input(
            "Your education, comma-separated (optional): "
        ).strip()
        profile = {
            "candidate": {"name": name or "Job seeker"},
            "education": [
                value.strip()
                for value in education_input.split(",")
                if value.strip()
            ],
            "target_roles": [
                value.strip()
                for value in (
                    roles_input or "Data Analyst, Data Scientist"
                ).split(",")
                if value.strip()
            ],
            "skills": {
                "technical": [
                    value.strip()
                    for value in skills_input.split(",")
                    if value.strip()
                ]
            },
        }
        _write_config_if_missing(
            profile_path,
            yaml.safe_dump(profile, sort_keys=False, allow_unicode=True),
        )
    else:
        print(f"Preserving existing configuration: {profile_path}")

    if not preferences_path.exists():
        locations_input = input(
            "Preferred locations, comma-separated [Remote, Bangalore]: "
        ).strip()
        preferences = {
            "job_search": {
                "roles": ["Data Analyst", "Data Scientist"],
                "locations": [
                    value.strip()
                    for value in (
                        locations_input or "Remote, Bangalore"
                    ).split(",")
                    if value.strip()
                ],
                "work_modes": ["Remote", "Hybrid"],
                "experience": {"minimum": 0, "maximum": 2},
                "max_searches_per_run": 8,
                "posted_within_hours": 24,
                "max_jobs_per_run": 30,
            },
            "matching": {
                "minimum_score": 75,
                "role_weight": 25,
                "skill_weight": 30,
                "experience_weight": 20,
                "location_weight": 10,
                "education_weight": 5,
                "freshness_weight": 5,
                "salary_weight": 5,
            },
            "application": {"mode": "review", "auto_apply": False},
            "resume_tailoring": {
                "enabled": False,
                "allow_cloud_data_sharing": False,
                "upload_best_draft_to_profiles": False,
                "resume_path": "data/resume.pdf",
                "output_directory": "data/processed/resumes",
            },
        }
        _write_config_if_missing(
            preferences_path,
            yaml.safe_dump(preferences, sort_keys=False, allow_unicode=True),
        )
    else:
        print(f"Preserving existing configuration: {preferences_path}")

    source_defaults = {
        "naukri": True,
        "instahyre": True,
        "foundit": True,
        "shine": True,
        "company_careers": False,
    }
    source_content = json.dumps(
        {
            "sources": source_defaults,
            "notes": (
                "Set a source to false to disable it. Company careers "
                "requires enabled companies in company_careers.json."
            ),
        },
        indent=2,
    ) + "\n"
    _write_config_if_missing(sources_path, source_content)

    careers_content = json.dumps(
        {
            "settings": {
                "enabled": True,
                "minimum_match_score": 70,
                "include_equal_score": False,
                "request_delay_seconds": 3,
                "javascript_fallback": True,
            },
            "companies": [],
        },
        indent=2,
    ) + "\n"
    _write_config_if_missing(careers_path, careers_content)
    print(
        "\nSetup complete. Add your resume at data/resume.pdf if needed, "
        "review config/job_preferences.yaml and config/job_sources.json, "
        "add companies in config/company_careers.json, then run "
        "python main.py --run-all."
    )
    print(
        "Resume uploads and external profile updates are not performed by "
        "--run-all. Resume drafts are only generated when enabled in config."
    )


def run_all_workflow(
    source_config_path: Path | str = Path("config/job_sources.json"),
    summary_path: Path | str | None = None,
) -> dict:
    """Run each enabled discovery source independently and summarize results."""
    source_config_path = Path(source_config_path)
    if not source_config_path.is_file():
        raise FileNotFoundError(
            f"Missing {source_config_path}. Run `python main.py --setup` "
            "first, then enable the job sources you want."
        )
    try:
        source_config = json.loads(
            source_config_path.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            f"Could not read source configuration: {source_config_path}"
        ) from error
    sources = source_config.get("sources") if isinstance(
        source_config, dict
    ) else None
    if not isinstance(sources, dict):
        raise ValueError(
            "config/job_sources.json must contain a 'sources' object."
        )
    unknown_sources = set(sources).difference(RUN_ALL_SOURCES)
    if unknown_sources:
        raise ValueError(
            "Unknown run-all source(s): "
            + ", ".join(sorted(unknown_sources))
        )
    if any(not isinstance(value, bool) for value in sources.values()):
        raise ValueError("Every job source setting must be true or false.")
    if not any(sources.get(source, False) for source in RUN_ALL_SOURCES):
        raise ValueError(
            "No job sources are enabled in config/job_sources.json."
        )

    config_manager = ConfigManager()
    matching_threshold = config_manager.get_minimum_score()
    profile_manager = ProfileManager("config/profile.yaml")
    profile_manager.load_profile()
    profile_manager.get_all_skills()
    profile_manager.get_target_roles()
    profile_manager.get_education()
    config_manager.get_job_search_config()

    started_at = datetime.now().astimezone()
    if summary_path is None:
        summary_path = (
            Path("data/reports")
            / f"run_all_summary_{started_at.strftime('%Y%m%d_%H%M%S')}.json"
        )
    else:
        summary_path = Path(summary_path)

    runners = {
        "naukri": lambda: main(
            run_review=False,
            headless=True,
            update_profiles=False,
            raise_errors=True,
        ),
        "instahyre": lambda: run_instahyre_search(headless=True),
        "foundit": lambda: run_foundit_search(headless=True),
        "shine": lambda: run_shine_search(
            headless=True,
            allow_upload=False,
        ),
        "company_careers": run_company_careers_search,
    }
    source_results = []
    for source in RUN_ALL_SOURCES:
        if not sources.get(source, False):
            source_results.append({
                "source": source,
                "status": "disabled",
                "message": "Disabled in config/job_sources.json.",
            })
            continue
        print(f"\n========== RUN-ALL SOURCE: {source} ==========")
        source_started = time.monotonic()
        try:
            runners[source]()
        except Exception as error:
            source_results.append({
                "source": source,
                "status": "failed",
                "duration_seconds": round(
                    time.monotonic() - source_started,
                    2,
                ),
                "error": f"{type(error).__name__}: {error}",
            })
            logging.exception("Run-all source failed: %s", source)
            print(
                f"Source {source} failed: "
                f"{type(error).__name__}: {error}"
            )
        else:
            source_results.append({
                "source": source,
                "status": "succeeded",
                "duration_seconds": round(
                    time.monotonic() - source_started,
                    2,
                ),
            })

    export_results = []
    export_started = time.monotonic()
    try:
        tracker_path = export_jobs()
    except Exception as error:
        export_results.append({
            "name": "local_job_tracker",
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
        })
        logging.exception("Run-all Excel tracker export failed.")
    else:
        export_results.append({
            "name": "local_job_tracker",
            "status": "succeeded",
            "path": str(tracker_path),
            "duration_seconds": round(
                time.monotonic() - export_started,
                2,
            ),
        })

    try:
        stored_jobs = JobRepository().get_all_jobs()
    except Exception as error:
        database_summary = {
            "status": "failed",
            "error": f"{type(error).__name__}: {error}",
        }
        logging.exception("Run-all database summary could not be collected.")
    else:
        database_summary = {
            "status": "succeeded",
            "total_jobs": len(stored_jobs),
            "jobs_at_or_above_match_threshold": sum(
                float(job.get("match_score") or 0) >= matching_threshold
                for job in stored_jobs
            ),
            "match_threshold": matching_threshold,
        }

    succeeded = sum(
        result["status"] == "succeeded"
        for result in source_results
    )
    failed = sum(
        result["status"] == "failed"
        for result in source_results
    )
    enabled_count = succeeded + failed
    overall_status = (
        "failed"
        if failed and not succeeded
        else "partial"
        if failed or any(
            result["status"] == "failed" for result in export_results
        ) or database_summary["status"] == "failed"
        else "succeeded"
    )
    completed_at = datetime.now().astimezone()
    summary = {
        "started_at": started_at.isoformat(timespec="seconds"),
        "completed_at": completed_at.isoformat(timespec="seconds"),
        "overall_status": overall_status,
        "enabled_sources": enabled_count,
        "succeeded_sources": succeeded,
        "failed_sources": failed,
        "external_profile_updates": False,
        "resume_uploads": False,
        "applications_submitted": False,
        "database": database_summary,
        "sources": source_results,
        "exports": export_results,
    }
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\nRun-all status: {overall_status}")
    print(f"Run summary saved: {summary_path}")
    return summary


def update_candidate_platform(
    platform: str,
    platform_config: dict,
    resume_path: str,
    resume_tailoring,
    playwright=None,
    reconcile_profile_fields: bool = False,
    headless: bool = False,
    apply_profile_fields: bool = False,
) -> list[str]:
    """Upload a changed resume and review or apply supported profile fields."""
    if headless:
        browser = CandidatePlatformBrowser(
            platform,
            headless=True,
            platform_config=platform_config,
        )
    else:
        browser = CandidatePlatformBrowser(
            platform,
            platform_config=platform_config,
        )
    failures = []
    try:
        browser.start_persistent(
            platform_config.get(
                "browser_profile_directory",
                f"data/{platform}_browser_profile",
            ),
            playwright=playwright,
        )
    except (
        OSError,
        PlaywrightError,
        RuntimeError,
        ValueError,
    ) as error:
        browser.close()
        return [
            f"{platform.title()} browser could not be started: "
            f"{type(error).__name__}: {error}"
        ]

    try:
        platform_resume = platform_config.get("resume_path", resume_path)
        if platform_config.get("update_resume", False):
            try:
                uploader = PlatformResumeUploader(
                    platform,
                    platform_config.get(
                        "upload_state_file",
                        f"data/{platform}_resume_upload.json",
                    ),
                )
                if uploader.update_if_changed(browser, platform_resume):
                    print(
                        f"{platform.title()} profile resume updated from: "
                        f"{platform_resume}"
                    )
            except (
                OSError,
                PlaywrightError,
                RuntimeError,
                ValueError,
            ) as error:
                failures.append(
                    f"{platform.title()} resume upload failed: "
                    f"{type(error).__name__}: {error}"
                )

        if platform_config.get("update_profile_fields", False):
            try:
                profile_updater = PlatformProfileUpdater(
                    platform,
                    platform_config.get(
                        "profile_update_state_file",
                        f"data/{platform}_profile_update.json",
                    ),
                )
                reconcile_platform_fields = (
                    platform == "foundit" or reconcile_profile_fields
                )
                if (
                    not profile_updater.is_current(platform_resume)
                    or reconcile_platform_fields
                ):
                    if not resume_tailoring:
                        raise RuntimeError(
                            "Resume tailoring is required to extract profile "
                            "fields from the source resume."
                        )
                    proposal_path = Path(
                        platform_config.get(
                            "profile_proposal_file",
                            f"data/processed/"
                            f"{platform}_profile_update_proposal.json",
                        )
                    )
                    proposal = _create_or_load_profile_proposal(
                        resume_tailoring,
                        platform_config.get(
                            "profile_update_sections",
                            ["skills", "employment", "projects"],
                        ),
                        proposal_path,
                        force=reconcile_platform_fields and apply_profile_fields,
                    )
                    if not apply_profile_fields:
                        if proposal.get("applied") is True:
                            print(
                                f"{platform.title()} proposal was already "
                                "applied; no profile fields were changed."
                            )
                        else:
                            print(
                                f"{platform.title()} profile proposal saved "
                                f"for review: {proposal_path}. No profile "
                                "fields were changed."
                            )
                    elif _confirm_profile_proposal(
                        platform,
                        proposal_path,
                        proposal,
                    ):
                        updated_fields = (
                            profile_updater.update_if_changed(
                                browser,
                                platform_resume,
                                proposal,
                                force=reconcile_platform_fields,
                            )
                        )
                        _record_profile_proposal_applied(
                            proposal,
                            proposal_path,
                            updated_fields,
                        )
                        if updated_fields:
                            print(
                                f"{platform.title()} profile fields updated "
                                "from the resume: "
                                f"{', '.join(updated_fields)}"
                            )
                        else:
                            print(
                                f"{platform.title()} profile fields already "
                                "match resume-supported records; existing "
                                "records were preserved."
                            )
            except (
                OSError,
                PlaywrightError,
                RuntimeError,
                ValueError,
            ) as error:
                failures.append(
                    f"{platform.title()} profile-field update failed: "
                    f"{type(error).__name__}: {error}"
                )
    finally:
        browser.close()
    return failures


def _select_profile_resume(profile_config: dict) -> tuple[dict, str]:
    """Choose one PDF and apply it to a platform's update configuration."""
    configured_resume = profile_config.get(
        "resume_path",
        "data/resume.pdf",
    )
    resume_path = str(select_resume_pdf(configured_resume))
    selected_config = dict(profile_config)
    selected_config["resume_path"] = resume_path
    return selected_config, resume_path


def update_naukri_candidate_profile(
    browser: NaukriBrowser,
    profile_config: dict,
    resume_path: str,
    resume_tailoring,
    reconcile_profile_fields: bool = False,
    apply_profile_fields: bool = False,
) -> list[str]:
    """Upload a changed resume and review or apply Naukri profile fields."""
    failures = []
    if profile_config.get("update_resume", False):
        try:
            uploader = NaukriResumeUploader(
                profile_config.get(
                    "upload_state_file",
                    "data/profile_resume_upload.json",
                )
            )
            if uploader.update_if_changed(browser, resume_path):
                print(f"Naukri profile resume updated from: {resume_path}")
        except (
            OSError,
            PlaywrightError,
            RuntimeError,
            ValueError,
        ) as error:
            failures.append(
                "Naukri resume upload failed: "
                f"{type(error).__name__}: {error}"
            )

    if profile_config.get("update_profile_fields", False):
        try:
            profile_updater = PlatformProfileUpdater(
                "naukri",
                profile_config.get(
                    "profile_update_state_file",
                    "data/naukri_profile_update.json",
                ),
            )
            if (
                not profile_updater.is_current(resume_path)
                or reconcile_profile_fields
            ):
                if not resume_tailoring:
                    raise RuntimeError(
                        "Resume tailoring is required to extract Naukri "
                        "profile fields."
                    )
                proposal_path = Path(
                    profile_config.get(
                        "profile_proposal_file",
                        "data/processed/profile_update_proposal.json",
                    )
                )
                proposal = _create_or_load_profile_proposal(
                    resume_tailoring,
                    profile_config.get(
                        "profile_update_sections",
                        ["headline", "skills", "projects"],
                    ),
                    proposal_path,
                    force=reconcile_profile_fields and apply_profile_fields,
                )
                if not apply_profile_fields:
                    if proposal.get("applied") is True:
                        print(
                            "Naukri profile proposal was already applied; "
                            "no profile fields were changed."
                        )
                    else:
                        print(
                            "Naukri profile proposal saved for review: "
                            f"{proposal_path}. No profile fields were changed."
                        )
                elif _confirm_profile_proposal(
                    "naukri",
                    proposal_path,
                    proposal,
                ):
                    updated_fields = profile_updater.update_if_changed(
                        browser,
                        resume_path,
                        proposal,
                        force=reconcile_profile_fields,
                    )
                    _record_profile_proposal_applied(
                        proposal,
                        proposal_path,
                        updated_fields,
                    )
                    if updated_fields:
                        print(
                            "Naukri profile fields updated from the resume: "
                            f"{', '.join(updated_fields)}"
                        )
                    else:
                        print(
                            "Naukri profile fields already match the "
                            "resume-supported details."
                        )
        except (
            OSError,
            PlaywrightError,
            RuntimeError,
            ValueError,
        ) as error:
            failures.append(
                "Naukri profile-field update failed: "
                f"{type(error).__name__}: {error}"
            )
    return failures


def upload_resume_to_enabled_profiles(
    resume_path: str,
    naukri_config: dict,
    platform_configs: dict,
    naukri_browser: NaukriBrowser | None = None,
    playwright=None,
    headless: bool = False,
) -> list[str]:
    """Upload one selected tailored resume to enabled platforms."""
    failures = []
    if naukri_config.get("update_resume", False):
        if naukri_browser is None:
            failures.append(
                "Naukri tailored-resume upload requires an active Naukri "
                "browser session. Use --update-naukri-profile "
                "--allow-resume-upload."
            )
        else:
            try:
                uploader = NaukriResumeUploader(
                    naukri_config.get(
                        "upload_state_file",
                        "data/profile_resume_upload.json",
                    )
                )
                if uploader.update_if_changed(naukri_browser, resume_path):
                    print(f"Naukri profile resume updated from: {resume_path}")
            except (
                OSError,
                PlaywrightError,
                RuntimeError,
                ValueError,
            ) as error:
                failures.append(
                    "Naukri tailored-resume upload failed: "
                    f"{type(error).__name__}: {error}"
                )

    for platform, platform_config in platform_configs.items():
        if not platform_config.get("update_resume", False):
            continue

        if headless:
            browser = CandidatePlatformBrowser(
                platform,
                headless=True,
                platform_config=platform_config,
            )
        else:
            browser = CandidatePlatformBrowser(
                platform,
                platform_config=platform_config,
            )
        try:
            browser.start_persistent(
                platform_config.get(
                    "browser_profile_directory",
                    f"data/{platform}_browser_profile",
                ),
                playwright=playwright,
            )
            uploader = PlatformResumeUploader(
                platform,
                platform_config.get(
                    "upload_state_file",
                    f"data/{platform}_resume_upload.json",
                ),
            )
            if uploader.update_if_changed(browser, resume_path):
                print(
                    f"{platform.title()} profile resume updated from: "
                    f"{resume_path}"
                )
        except (
            OSError,
            PlaywrightError,
            RuntimeError,
            ValueError,
        ) as error:
            failures.append(
                f"{platform.title()} tailored-resume upload failed: "
                f"{type(error).__name__}: {error}"
            )
        finally:
            browser.close()

    return failures


def suggest_roles_for_resume(resume_path: str) -> dict:
    """Analyze a resume and return role/location suggestions.

    Uses the resume tailoring AI to extract suggested roles, locations,
    and skills gaps. Designed for end-users who are not comfortable
    with YAML/config files.
    """
    config_manager = ConfigManager()
    return analyze_resume_and_suggest_roles(resume_path, config_manager)


def analyze_resume_and_suggest_roles(resume_path: str, config_manager: ConfigManager | None = None) -> dict:
    """Analyze a resume and suggest target roles, locations, and skills gap.

    Returns a dict with:
    - suggested_roles: list of (role, match_reason) sorted descending
    - suggested_locations: list of (location, frequency) sorted descending
    - skills_gap: list of skills mentioned in common job descriptions but missing from resume
    - resume_summary: dict of extracted resume facts (education, experience, key skills)
    """
    if config_manager is None:
        config_manager = ConfigManager()
    tailoring_config = config_manager.get_resume_tailoring_config()
    resume_tailoring = ResumeTailoringService.from_config(tailoring_config)
    if not resume_tailoring:
        raise RuntimeError("Resume tailoring must be enabled to analyze resume.")

    resume_path = Path(resume_path)
    if not resume_path.is_file():
        raise FileNotFoundError(f"Resume file not found: {resume_path}")

    # Extract resume text using PyPDF2 or pypdf
    try:
        import PyPDF2
        pdf = PyPDF2.PdfReader(str(resume_path))
        resume_text = ""
        for page in pdf.pages:
            resume_text += page.extract_text() or ""
    except ImportError:
        import pypdf
        pdf = pypdf.PdfReader(str(resume_path))
        resume_text = ""
        for page in pdf.pages:
            resume_text += page.extract_text() or ""

    # Use AI to analyze
    ai_service = resume_tailoring
    prompt = (
        "Analyze the following resume text. Extract:\n"
        "1. Target roles the candidate is suited for (list up to 5 with brief reason).\n"
        "2. Preferred locations (city names, rank by frequency).\n"
        "3. Key skills already present in the resume.\n"
        "4. Skills commonly found in Naukri Data/Analytics job descriptions "
        "but missing from this resume.\n"
        "5. Total professional experience (years).\n"
        "6. Education degrees.\n\n"
        "Return valid JSON only with these keys: "
        "{suggested_roles: [ {role: string, match_reason: string} ], "
        "suggested_locations: [ {location: string, frequency: number} ], "
        "skills_gap: [string], "
        "resume_summary: {education: [string], total_experience: number, "
        "key_skills: [string]} }\n\n"
        "Source resume:\n"
        f"{resume_text}"
    )
    raw = ai_service.complete_prompt(prompt, response_format="json")
    import json as _json
    result = _json.loads(raw.strip())

    # Post-process: ensure suggested_locations is sorted by frequency desc
    if "suggested_locations" in result and result["suggested_locations"]:
        result["suggested_locations"].sort(key=lambda x: x.get("frequency", 0), reverse=True)

    if "suggested_roles" in result and result["suggested_roles"]:
        result["suggested_roles"].sort(
            key=lambda x: x.get("match_reason", ""), reverse=False
        )

    return result


def main(
    run_review=True,
    headless=False,
    update_profiles=True,
    raise_errors=False,
    allow_resume_upload=False,
):

    if allow_resume_upload and (headless or not run_review):
        raise ValueError(
            "Resume uploads require an interactive, review-enabled run."
        )

    print("\n========== NAUKRI JOB PIPELINE ==========")

    config_manager = ConfigManager()
    profile_config = config_manager.get_naukri_profile_config()
    resume_config = config_manager.get_resume_tailoring_config()
    profile_update_enabled = (
        allow_resume_upload
        and profile_config.get("update_resume", False)
    )
    naukri_profile_fields_enabled = profile_config.get(
        "update_profile_fields",
        False,
    )
    source_resume = profile_config.get(
        "resume_path",
        resume_config.get("resume_path", "data/resume.pdf"),
    )
    upload_best_draft = (
        allow_resume_upload
        and update_profiles
        and resume_config.get("upload_best_draft_to_profiles", False)
    )

    browser = NaukriBrowser(headless=headless)

    try:

        resume_tailoring = ResumeTailoringService.from_config(resume_config)

        if resume_tailoring:
            if upload_best_draft:
                print(
                    "Resume tailoring is enabled. Drafts will be saved "
                    "locally; the highest-scoring draft at or above the "
                    "match threshold will be uploaded to enabled profiles."
                )
            else:
                print(
                    "Resume tailoring is enabled. Drafts will be saved "
                    "locally for manual review."
                )

        # ==================================================
        # 1. Start browser
        # ==================================================

        if profile_update_enabled or naukri_profile_fields_enabled:
            browser.start_persistent(
                profile_config.get(
                    "browser_profile_directory",
                    "data/naukri_browser_profile",
                )
            )
            initial_naukri_config = dict(profile_config)
            initial_naukri_config["update_resume"] = profile_update_enabled
            if upload_best_draft:
                initial_naukri_config["update_resume"] = False
            if update_profiles:
                for failure in update_naukri_candidate_profile(
                    browser,
                    initial_naukri_config,
                    source_resume,
                    resume_tailoring,
                    apply_profile_fields=True,
                ):
                    print(f"\n{failure}")
        else:
            browser.start()

        if update_profiles:
            for platform, platform_config in (
                config_manager.get_resume_platform_configs().items()
            ):
                if not (
                    (
                        allow_resume_upload
                        and platform_config.get("update_resume", False)
                    )
                    or platform_config.get("update_profile_fields", False)
                ):
                    continue
                initial_platform_config = dict(platform_config)
                initial_platform_config["update_resume"] = (
                    allow_resume_upload
                    and platform_config.get("update_resume", False)
                )
                if upload_best_draft:
                    initial_platform_config["update_resume"] = False
                failures = update_candidate_platform(
                    platform,
                    initial_platform_config,
                    source_resume,
                    resume_tailoring,
                    playwright=browser.playwright,
                    headless=headless,
                )
                for failure in failures:
                    print(
                        f"\n{failure}"
                    )

        # ==================================================
        # 2. Search Naukri
        # ==================================================

        search_config = (
            config_manager.get_job_search_config()
        )

        roles = search_config.get("roles", [])
        locations = search_config.get("locations", [])
        if not roles or not locations:
            raise ValueError(
                "At least one target role and location must be configured."
            )

        max_searches = max(
            1,
            int(
                search_config.get(
                    "max_searches_per_run",
                    len(roles) * len(locations),
                )
            ),
        )
        selected_queries = _select_search_queries(
            roles=roles,
            locations=locations,
            max_searches=max_searches,
            day_offset=date.today().toordinal(),
        )

        # Search every configured role first, then rotate through additional
        # locations while keeping the daily search count bounded.
        jobs_by_url = {}
        posted_within_hours = int(
            search_config.get("posted_within_hours", 24)
        )
        experience = search_config.get("experience")
        freshness_matcher = FreshnessMatcher()
        for index, (role, location) in enumerate(selected_queries, start=1):
            print(
                f"\nSearch {index}/{len(selected_queries)}: "
                f"{role} in {location}"
            )
            browser.search_jobs(
                role=role,
                location=location,
                posted_within_hours=posted_within_hours,
                experience=experience,
            )
            if browser.detect_access_denied():
                print(
                    "Naukri denied access to the search page. Stopping "
                    "without retrying or attempting to bypass the denial."
                )
                return
            if browser.detect_security_challenge():
                print(
                    "Security challenge detected. Stop the scheduled run "
                    "and complete it manually in the browser."
                )
                return
            for job_card in browser.get_job_cards():
                posted = job_card.get("posted", "")
                # Tiered freshness: 1 hour, 6 hours, then the configured
                # window. A job posted 3 hours ago matches the 6-hour window
                # rather than the 24-hour one, surfacing the freshest jobs first.
                freshness_window = freshness_matcher.best_window(
                    posted,
                    [1, 6, posted_within_hours],
                )
                age_hours = freshness_matcher.age_hours(posted)
                if (
                    age_hours is not None
                    and age_hours > posted_within_hours
                ):
                    print(
                        "Skipping listing outside the configured posting "
                        "window: "
                        f"{job_card.get('title', 'Unknown')} ({posted})"
                    )
                    continue
                if freshness_window is not None:
                    job_card["freshness_window_hours"] = freshness_window
                job_url = job_card.get("job_url")
                if job_url:
                    jobs_by_url.setdefault(job_url, job_card)

        # ==================================================
        # 3. Get unique job cards from the selected searches
        # ==================================================

        jobs = list(jobs_by_url.values())
        jobs.sort(
            key=lambda job: FreshnessMatcher.ordering_key(
                job.get("posted", "")
            )
        )

        print(f"\nJobs found: {len(jobs)}")

        if not jobs:
            print("No jobs found.")

        # ==================================================
        # 4. Apply the configured per-run job limit
        # ==================================================

        max_jobs_per_run = max(
            1,
            int(search_config.get("max_jobs_per_run", 20)),
        )
        jobs_to_process = jobs[:max_jobs_per_run]

        print(
            f"\nProcessing {len(jobs_to_process)} jobs..."
        )

        # ==================================================
        # 5. Load candidate profile
        # ==================================================

        profile_manager = ProfileManager(
            "config/profile.yaml"
        )

        profile_manager.load_profile()

        candidate_skills = (
            profile_manager.get_all_skills()
        )

        target_roles = (
            profile_manager.get_target_roles()
        )

        # ==================================================
        # 6. Load search preferences
        # ==================================================

        preferred_locations = (
            search_config.get(
                "locations",
                []
            )
        )

        preferred_work_modes = (
            search_config.get(
                "work_modes",
                []
            )
        )

        experience_config = (
            search_config.get(
                "experience",
                {}
            )
        )

        candidate_min_experience = (
            experience_config.get(
                "minimum",
                0
            )
        )

        candidate_max_experience = (
            experience_config.get(
                "maximum",
                2
            )
        )

        # ==================================================
        # 7. Create JobEvaluator
        # ==================================================

        evaluator = JobEvaluator(
            candidate_skills=candidate_skills,
            target_roles=target_roles,
            preferred_locations=preferred_locations,
            preferred_work_modes=preferred_work_modes,
            candidate_min_experience=(
                candidate_min_experience
            ),
            candidate_max_experience=(
                candidate_max_experience
            ),
            candidate_education=profile_manager.get_education()
        )

        # ==================================================
        # 8. Create repository and application components
        # ==================================================

        repository = JobRepository()

        application_tracker = ApplicationTracker(
            repository
        )

        review_queue = ReviewQueue(
            repository=repository,
            application_tracker=application_tracker
        )

        captcha_handler = CaptchaHandler()
        notifier = Notifier()

        application_workflow = ApplicationWorkflow(
            permission_manager=PermissionManager(),
            application_tracker=application_tracker,
            captcha_handler=captcha_handler,
            notifier=notifier
        )

        # ==================================================
        # 9. Create JobCollector
        # ==================================================

        collector = JobCollector(
            evaluator=evaluator,
            repository=repository
        )

        # ==================================================
        # 10. Process each job
        # ==================================================

        resume_drafts = {}
        best_resume_draft = None
        best_resume_score = None

        for index, job in enumerate(
            jobs_to_process,
            start=1
        ):

            print(
                "\n"
                + "=" * 60
            )

            print(
                f"JOB {index} OF "
                f"{len(jobs_to_process)}"
            )

            print(
                "=" * 60
            )

            print(
                "\nTitle:",
                job.get("title", "")
            )

            print(
                "Company:",
                job.get("company", "")
            )

            print(
                "Location:",
                job.get("location", "")
            )

            print(
                "Experience:",
                job.get("experience", "")
            )

            print(
                "URL:",
                job.get("job_url", "")
            )

            # ==================================================
            # 11. Extract complete job details
            # ==================================================

            print(
                "\nExtracting complete job details..."
            )

            job = browser.extract_job_details(
                job
            )

            print(
                "\n========== EXTRACTED JOB DESCRIPTION =========="
            )

            print(
                job.get(
                    "job_description",
                    ""
                )[:5000]
            )

            print(
                "========== END JOB DESCRIPTION =========="
            )

            # ==================================================
            # 12. Security challenge check
            # ==================================================

            if job.get(
                "security_challenge",
                False
            ):

                print(
                    "\nSecurity challenge detected."
                )

                print(
                    "Manual action is required."
                )

                print(
                    "Stopping pipeline."
                )

                return

            # ==================================================
            # 13. Make sure JD exists
            # ==================================================

            job_description = job.get(
                "job_description",
                ""
            )

            if not job_description:

                print(
                    "\nJob description is empty."
                )

                print(
                    "Skipping this job."
                )

                continue

            description_quality_issues = job.get(
                "description_quality_issues",
                [],
            )
            if description_quality_issues:
                print(
                    "\nSkipping job because the extracted description "
                    "contains page-interface text:"
                )
                for issue in description_quality_issues:
                    print(f"- {issue}")
                continue

            # ==================================================
            # 14. Send job to JobCollector
            # ==================================================

            print(
                "\nSending job to JobCollector..."
            )

            result = collector.process_job(
                job_description=job_description,
                job_url=job["job_url"],
                source="Naukri",
                job_metadata=job
            )

            # ==================================================
            # 15. Get evaluation
            # ==================================================

            evaluation = result[
                "evaluation"
            ]

            processed_job = result[
                "job"
            ]

            workflow_result = (
                application_workflow.process_job(
                    processed_job,
                    page_text=processed_job.get(
                        "job_description",
                        ""
                    )
                )
            )

            if (
                resume_tailoring
                and processed_job.get("match_score", 0)
                >= config_manager.get_minimum_score()
            ):
                try:
                    draft_path = resume_tailoring.create_draft(processed_job)
                except (OSError, RuntimeError, ValueError) as error:
                    print(
                        "\nResume draft failed for "
                        f"{processed_job.get('title', 'Unknown')} at "
                        f"{processed_job.get('company', 'Unknown')}: "
                        f"{type(error).__name__}: {error}"
                    )
                else:
                    print(f"\nTailored resume draft saved: {draft_path}")
                    resume_drafts[processed_job["job_url"]] = str(draft_path)
                    match_score = float(
                        processed_job.get("match_score", 0) or 0
                    )
                    if (
                        best_resume_score is None
                        or match_score > best_resume_score
                    ):
                        best_resume_draft = draft_path
                        best_resume_score = match_score

            # ==================================================
            # 16. Display evaluation
            # ==================================================

            print(
                "\n---------- EVALUATION ----------"
            )

            print(
                "\nJob Title:"
            )

            print(
                processed_job["title"]
            )

            print(
                "\nCompany:"
            )

            print(
                processed_job["company"]
            )

            print(
                "\nRole Match:"
            )

            print(
                evaluation[
                    "role_match"
                ]
            )

            print(
                "\nSkill Match:"
            )

            print(
                evaluation[
                    "skill_match"
                ]
            )

            print(
                "\nExperience Match:"
            )

            print(
                evaluation[
                    "experience_match"
                ]
            )

            print(
                "\nLocation Match:"
            )

            print(
                evaluation[
                    "location_match"
                ]
            )

            print(
                "\nFinal Match Score:"
            )

            print(
                evaluation[
                    "final_score"
                ]
            )

            print(
                "\nScore Category:"
            )

            print(
                evaluation[
                    "score_category"
                ]
            )

            print(
                "\nApplication Status:"
            )

            print(
                workflow_result[
                    "status"
                ]
            )

            print(
                "\nInserted Into Database:"
            )

            print(
                result[
                    "inserted"
                ]
            )

            print(
                "\nUpdated in Database:"
            )

            print(
                result[
                    "updated"
                ]
            )

        # ==================================================
        # 17. Review pending jobs
        # ==================================================

        if upload_best_draft:
            resume_to_upload = best_resume_draft or source_resume
            if best_resume_draft:
                print(
                    "\nUploading the highest-scoring tailored resume "
                    f"(match score: {best_resume_score}) to enabled profiles. "
                    "The source resume file will not be changed."
                )
            else:
                print(
                    "\nNo qualifying tailored resume was created. Syncing "
                    "the source resume to enabled profiles instead."
                )
            for failure in upload_resume_to_enabled_profiles(
                str(resume_to_upload),
                profile_config,
                config_manager.get_resume_platform_configs(),
                browser,
                playwright=browser.playwright,
                headless=headless,
            ):
                print(f"\n{failure}")

        print(
            "\n========== STARTING REVIEW QUEUE =========="
        )

        if run_review:
            application_config = config_manager.get_application_config()
            submission_callback = None
            if application_config.get("auto_apply", False):
                maximum_applications = int(
                    application_config.get(
                        "maximum_applications_per_day", 15
                    )
                )
                auto_approve_rules = application_config.get(
                    "auto_approve_rules",
                    {},
                )
                permission_manager = PermissionManager()

                def submit_approved_job(job):
                    attempts_today = (
                        repository.get_application_attempt_count_today()
                    )
                    if attempts_today >= maximum_applications:
                        return {
                            "status": "LIMIT_REACHED",
                            "message": (
                                "The configured daily application limit "
                                f"({maximum_applications}) has been reached."
                            ),
                        }

                    if auto_approve_rules.get("enabled", False):
                        can_auto_approve, failing_rule = (
                            permission_manager.evaluate_auto_approve_rules(
                                job,
                                auto_approve_rules,
                            )
                        )
                        if not can_auto_approve:
                            application_tracker.mark_skipped(
                                job["job_url"],
                                reason=failing_rule,
                            )
                            return {
                                "status": "SKIPPED",
                                "message": (
                                    "Job skipped by auto-approve rule: "
                                    f"{failing_rule}"
                                ),
                            }

                    result = browser.submit_application(job)
                    if result["status"] == "APPLIED":
                        application_tracker.mark_applied(job["job_url"])
                        notifier.notify_application_status(
                            job.get("title", "Unknown"),
                            job.get("company", "Unknown"),
                            "APPLIED",
                        )
                    elif result["status"] == "ALREADY_APPLIED":
                        application_tracker.mark_already_applied(
                            job["job_url"]
                        )
                    elif result["status"] == "UNCONFIRMED":
                        application_tracker.mark_application_unconfirmed(
                            job["job_url"]
                        )
                    return result

                submission_callback = submit_approved_job

            review_queue.review_jobs_interactively(
                submission_callback=submission_callback,
                resume_drafts=resume_drafts,
            )
        else:
            if headless:
                pending_jobs = review_queue.get_pending_jobs()
                for job in pending_jobs:
                    repository.update_status(
                        job["job_url"],
                        "needs_review",
                    )
                    job["status"] = "needs_review"
                report_paths = write_headless_review_report(pending_jobs)
                print(
                    "\nHeadless review report saved: "
                    f"{report_paths['markdown']}"
                )
            print(
                "\nJobs remain in the review queue. No applications were "
                "submitted because interactive approval was not enabled."
            )

        print(f"Excel job tracker refreshed: {export_jobs()}")

        # ==================================================
        # 18. Processing completed
        # ==================================================

        print(
            "\n"
            + "=" * 60
        )

        print(
            "JOB PIPELINE RUN COMPLETED"
        )

        print(
            "=" * 60
        )

    except Exception as error:

        print(
            "\n========== TEST FAILED =========="
        )

        print(
            type(error).__name__
        )

        print(
            error
        )
        if raise_errors:
            raise

    finally:

        browser.close()

        print(
            "\nBrowser closed."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Search for matching jobs, update the profile resume, and "
            "create resume drafts."
        )
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--setup",
        action="store_true",
        help=(
            "Create missing first-run profile, preferences, and source "
            "configuration without overwriting existing files."
        ),
    )
    actions.add_argument(
        "--run-all",
        action="store_true",
        help=(
            "Run each enabled public job source, prepare configured local "
            "resume drafts, export reports, and save a run summary."
        ),
    )
    actions.add_argument(
        "--suggest-roles",
        action="store_true",
        help=(
            "Analyze data/resume.pdf and suggest target roles, locations, "
            "and skills gaps using AI. Requires resume tailoring enabled."
        ),
    )
    actions.add_argument(
        "--schedule",
        action="store_true",
        help="Run the pipeline daily at the configured local time.",
    )
    actions.add_argument(
        "--headless-run",
        action="store_true",
        help=(
            "Run the full pipeline without terminal prompts and write the "
            "pending review queue to the daily report."
        ),
    )
    actions.add_argument(
        "--search-instahyre",
        action="store_true",
        help=(
            "Search Instahyre and add matching listings to the local review "
            "queue without submitting applications."
        ),
    )
    actions.add_argument(
        "--search-foundit",
        action="store_true",
        help=(
            "Search public Foundit listings, score them against the resume, "
            "and add preferred-location matches to the local review queue."
        ),
    )
    actions.add_argument(
        "--search-shine",
        action="store_true",
        help=(
            "Search fresh Shine listings, score them against the resume, "
            "and create drafts for eligible descriptions."
        ),
    )
    actions.add_argument(
        "--import-linkedin-job",
        action="store_true",
        help=(
            "Paste a LinkedIn job description to score and track it, and "
            "create editable outreach drafts; nothing is sent."
        ),
    )
    actions.add_argument(
        "--export-jobs-excel",
        action="store_true",
        help="Export locally collected jobs to data/reports/job_tracker.xlsx.",
    )
    actions.add_argument(
        "--search-company-careers",
        action="store_true",
        help=(
            "Search configured company careers pages and export jobs scoring "
            "above the configured threshold."
        ),
    )
    actions.add_argument(
        "--search-naukri",
        action="store_true",
        help=(
            "Search Naukri using the configured resume-matched job pipeline."
        ),
    )
    actions.add_argument(
        "--generate-profile-text",
        choices=(
            "all",
            "naukri",
            "foundit",
            "indeed",
            "instahyre",
            "shine",
            "hirist",
            "wellfound",
            "linkedin",
        ),
        metavar="PLATFORM",
        help=(
            "Generate a daily headline and About proposal for one platform "
            "(or all enabled platforms); proposals are not posted."
        ),
    )
    actions.add_argument(
        "--apply-profile-text",
        choices=(
            "naukri",
            "foundit",
            "indeed",
            "instahyre",
            "shine",
            "hirist",
            "wellfound",
        ),
        metavar="PLATFORM",
        help=(
            "Apply the latest reviewed profile-text proposal where a "
            "supported editor exists; asks for confirmation before changes."
        ),
    )
    actions.add_argument(
        "--setup-naukri-session",
        action="store_true",
        help="Sign in manually and save a local Naukri browser session.",
    )
    resume_platforms = (
        "foundit",
        "indeed",
        "shine",
        "hirist",
        "wellfound",
    )
    for platform in resume_platforms:
        actions.add_argument(
            f"--setup-{platform}-session",
            action="store_true",
            help=(
                f"Sign in manually and save a local {platform.title()} "
                "browser session."
            ),
        )
    for platform in resume_platforms:
        actions.add_argument(
            f"--update-{platform}-profile",
            action="store_true",
            help=(
                f"Upload a changed {platform.title()} resume without "
                "running the Naukri job search."
            ),
        )
    actions.add_argument(
        "--update-all-profiles",
        action="store_true",
        help=(
            "Update all enabled resume platforms once without running "
            "the job search."
        ),
    )
    actions.add_argument(
        "--update-naukri-profile",
        action="store_true",
        help=(
            "Choose a PDF resume, then update Naukri profile fields without "
            "running the job search."
        ),
    )
    actions.add_argument(
        "--prepare-profile-update",
        action="store_true",
        help=(
            "Create a reviewable profile-field proposal from data/resume.pdf "
            "without changing profile fields."
        ),
    )
    parser.add_argument(
        "--allow-resume-upload",
        action="store_true",
        help=(
            "Explicitly allow resume uploads for an interactive pipeline, "
            "Shine search, or profile-update command."
        ),
    )
    arguments = parser.parse_args()

    platform_update_requested = any(
        getattr(arguments, f"update_{platform}_profile")
        for platform in resume_platforms
    )
    explicit_upload_action = (
        arguments.update_all_profiles
        or arguments.update_naukri_profile
        or platform_update_requested
    )
    if explicit_upload_action and not arguments.allow_resume_upload:
        parser.error(
            "Resume update commands require --allow-resume-upload after "
            "reviewing the selected resume and destination accounts."
        )
    if arguments.allow_resume_upload and (
        arguments.run_all or arguments.schedule or arguments.headless_run
    ):
        parser.error(
            "--allow-resume-upload cannot be used with unattended workflows."
        )
    action_selected = any(
        bool(value)
        for name, value in vars(arguments).items()
        if name != "allow_resume_upload"
    )
    if (
        arguments.allow_resume_upload
        and action_selected
        and not (arguments.search_shine or explicit_upload_action)
    ):
        parser.error(
            "--allow-resume-upload is only valid with an interactive "
            "pipeline, --search-shine, or a resume update command."
        )

    if arguments.setup:
        run_setup()
    elif arguments.run_all:
        run_summary = run_all_workflow()
        if run_summary["overall_status"] != "succeeded":
            sys.exit(1)
    elif arguments.generate_profile_text:
        generate_profile_text(arguments.generate_profile_text)
    elif arguments.apply_profile_text:
        apply_profile_text(arguments.apply_profile_text)
    elif arguments.export_jobs_excel:
        export_jobs()
    elif arguments.search_company_careers:
        run_company_careers_search()
    elif arguments.search_naukri:
        main(update_profiles=False)
    elif arguments.search_instahyre:
        run_instahyre_search()
        print(f"Excel job tracker refreshed: {export_jobs()}")
    elif arguments.search_foundit:
        run_foundit_search()
        print(f"Excel job tracker refreshed: {export_jobs()}")
    elif arguments.search_shine:
        run_shine_search(allow_upload=arguments.allow_resume_upload)
        print(f"Excel job tracker refreshed: {export_jobs()}")
    elif arguments.import_linkedin_job:
        run_linkedin_job_import()
    elif arguments.setup_naukri_session:
        config_manager = ConfigManager()
        profile_config = config_manager.get_naukri_profile_config()
        browser = NaukriBrowser(headless=False)
        try:
            browser.start_persistent(
                profile_config.get(
                    "browser_profile_directory",
                    "data/naukri_browser_profile",
                )
            )
            browser.setup_naukri_login()
            input(
                "Sign in to Naukri in the opened browser. "
                "After you reach your account, press Enter here to save "
                "the session: "
            )
            print("Local Naukri browser session is ready.")
        finally:
            browser.close()
    elif any(
        getattr(arguments, f"setup_{platform}_session")
        for platform in resume_platforms
    ):
        platform = next(
            platform
            for platform in resume_platforms
            if getattr(arguments, f"setup_{platform}_session")
        )
        platform_config = ConfigManager().get_resume_platform_configs()[
            platform
        ]
        browser = CandidatePlatformBrowser(
            platform,
            headless=False,
            platform_config=platform_config,
        )
        try:
            browser.start_persistent(
                platform_config.get(
                    "browser_profile_directory",
                    f"data/{platform}_browser_profile",
                )
            )
            browser.setup_login()
            input(
                f"Sign in to {platform.title()} in the opened browser. "
                "After you reach your account, press Enter here to save "
                "the session: "
            )
            if platform == "shine":
                browser.verify_shine_session()
                print("Shine sign-in verified; the local session is ready.")
            else:
                print(f"Local {platform.title()} browser session is ready.")
        finally:
            browser.close()
    elif arguments.update_all_profiles:
        config_manager = ConfigManager()
        tailoring_config = config_manager.get_resume_tailoring_config()
        profile_config, naukri_resume = _select_profile_resume(
            config_manager.get_naukri_profile_config()
        )
        naukri_tailoring_config = dict(tailoring_config)
        naukri_tailoring_config["resume_path"] = naukri_resume
        naukri_tailoring = ResumeTailoringService.from_config(
            naukri_tailoring_config
        )
        browser = NaukriBrowser(headless=False)
        failures = []
        try:
            browser.start_persistent(
                profile_config.get(
                    "browser_profile_directory",
                    "data/naukri_browser_profile",
                )
            )
            failures.extend(
                update_naukri_candidate_profile(
                    browser,
                    profile_config,
                    naukri_resume,
                    naukri_tailoring,
                    reconcile_profile_fields=True,
                    apply_profile_fields=True,
                )
            )
        finally:
            browser.close()

        for platform, platform_config in (
            config_manager.get_resume_platform_configs().items()
        ):
            if not (
                platform_config.get("update_resume", False)
                or platform_config.get("update_profile_fields", False)
            ):
                continue
            platform_config = dict(platform_config)
            platform_config["resume_path"] = naukri_resume
            platform_resume = platform_config.get(
                "resume_path",
                naukri_resume,
            )
            platform_tailoring = None
            if platform_config.get("update_profile_fields", False):
                platform_tailoring_config = dict(tailoring_config)
                platform_tailoring_config["resume_path"] = platform_resume
                platform_tailoring = ResumeTailoringService.from_config(
                    platform_tailoring_config
                )
            failures.extend(
                update_candidate_platform(
                    platform,
                    platform_config,
                    platform_resume,
                    platform_tailoring,
                    reconcile_profile_fields=True,
                    apply_profile_fields=True,
                )
            )
        if failures:
            raise RuntimeError("; ".join(failures))
    elif any(
        getattr(arguments, f"update_{platform}_profile")
        for platform in resume_platforms
    ):
        platform = next(
            platform
            for platform in resume_platforms
            if getattr(arguments, f"update_{platform}_profile")
        )
        config_manager = ConfigManager()
        platform_config = config_manager.get_resume_platform_configs()[
            platform
        ]
        platform_config, resume_path = _select_profile_resume(
            platform_config
        )
        resume_tailoring = None
        if platform_config.get("update_profile_fields", False):
            resume_config = dict(
                config_manager.get_resume_tailoring_config()
            )
            resume_config["resume_path"] = resume_path
            resume_tailoring = ResumeTailoringService.from_config(
                resume_config
            )
            if not resume_tailoring:
                raise RuntimeError(
                    "Resume tailoring must be enabled to extract "
                    f"{platform.title()} profile fields."
                )
        failures = update_candidate_platform(
            platform,
            platform_config,
            resume_path,
            resume_tailoring,
            reconcile_profile_fields=True,
            apply_profile_fields=True,
        )
        if failures:
            raise RuntimeError("; ".join(failures))
    elif arguments.update_naukri_profile:
        config_manager = ConfigManager()
        profile_config, resume_path = _select_profile_resume(
            config_manager.get_naukri_profile_config()
        )
        resume_config = dict(config_manager.get_resume_tailoring_config())
        resume_config["resume_path"] = resume_path
        resume_tailoring = ResumeTailoringService.from_config(resume_config)
        browser = NaukriBrowser(headless=False)
        try:
            browser.start_persistent(
                profile_config.get(
                    "browser_profile_directory",
                    "data/naukri_browser_profile",
                )
            )
            failures = update_naukri_candidate_profile(
                browser,
                profile_config,
                resume_path,
                resume_tailoring,
                reconcile_profile_fields=True,
                apply_profile_fields=True,
            )
            if failures:
                raise RuntimeError("; ".join(failures))
        finally:
            browser.close()
    elif arguments.prepare_profile_update:
        config_manager = ConfigManager()
        profile_config = config_manager.get_naukri_profile_config()
        resume_config = config_manager.get_resume_tailoring_config()
        resume_config["resume_path"] = profile_config.get(
            "resume_path",
            resume_config.get("resume_path", "data/resume.pdf"),
        )
        resume_tailoring = ResumeTailoringService.from_config(resume_config)
        if not resume_tailoring:
            raise RuntimeError(
                "Resume tailoring must be enabled to prepare profile updates."
            )
        proposal_builder = ResumeProfileProposal(resume_tailoring)
        proposal = proposal_builder.create(
            profile_config.get(
                "profile_update_sections",
                [
                    "headline",
                    "summary",
                    "skills",
                    "employment",
                    "education",
                    "projects",
                    "certifications",
                ],
            )
        )
        proposal_path = proposal_builder.save(
            proposal,
            profile_config.get(
                "profile_proposal_file",
                "data/processed/profile_update_proposal.json",
            ),
        )
        print(
            f"Profile update proposal saved for review: {proposal_path}\n"
            "No headline, skills, work history, education, project, or "
            "certification fields were changed on Naukri."
        )
    elif arguments.schedule:
        schedule_config = ConfigManager().get_schedule_config()
        if not schedule_config.get("enabled", False):
            raise RuntimeError("Daily scheduling is disabled in configuration.")
        run_daily(
            task=lambda: main(run_review=False),
            run_at=schedule_config.get("time", "09:30"),
            timezone_name=schedule_config.get(
                "timezone", "Asia/Kolkata"
            ),
        )
    elif arguments.suggest_roles:
        try:
            result = suggest_roles_for_resume(
                resume_path="data/resume.pdf"
            )
            print("\n=== RESUME ANALYSIS & ROLE SUGGESTIONS ===\n")
            print(f"Resume: data/resume.pdf\n")

            # Suggested roles
            print("Suggested target roles:")
            if result.get("suggested_roles"):
                for entry in result["suggested_roles"]:
                    print(
                        f"  - {entry.get('role', '')}: "
                        f"{entry.get('match_reason', '')}"
                    )
            else:
                print("  (no roles could be determined)")

            # Suggested locations
            print("\nSuggested locations:")
            if result.get("suggested_locations"):
                for entry in result["suggested_locations"]:
                    print(
                        f"  - {entry.get('location', '')} "
                        f"(frequency: {entry.get('frequency', 0)})"
                    )
            else:
                print("  (no locations could be determined)")

            # Skills gap
            print("\nSkills gap (common in Data/Analytics jobs, missing from resume):")
            if result.get("skills_gap"):
                for skill in result["skills_gap"]:
                    print(f"  - {skill}")
            else:
                print("  (none identified)")

            # Resume summary
            summary = result.get("resume_summary", {})
            print("\nResume summary:")
            print(f"  Education: {summary.get('education', [])}")
            print(f"  Total experience: {summary.get('total_experience', 'N/A')} years")
            print(f"  Key skills: {', '.join(summary.get('key_skills', []))}")

            print("\n=== HOW TO USE ===")
            print(
                "1. Review the suggested roles/locations above."
            )
            print(
                "2. Edit config/profile.yaml to add/remove target roles."
            )
            print(
                "3. Edit config/job_preferences.yaml to add preferred locations."
            )
            print(
                "4. Run `python main.py --search-naukri` to start job search."
            )
        except FileNotFoundError as error:
            print(f"\nResume file not found: {error}")
            print(
                "Place a text-based PDF at data/resume.pdf "
                "or run `python main.py --setup-naukri-session` first."
            )
        except RuntimeError as error:
            print(f"\nError: {error}")
    else:
        main(
            run_review=not arguments.headless_run,
            headless=arguments.headless_run,
            allow_resume_upload=arguments.allow_resume_upload,
        )
