"""Review-first helpers for LinkedIn job imports and outreach drafts."""
from urllib.parse import urlparse


def validate_linkedin_job_url(job_url: str) -> str:
    """Return a normalized LinkedIn job URL or raise for other URLs."""
    normalized = job_url.strip()
    parsed = urlparse(normalized)
    if (
        parsed.scheme != "https"
        or parsed.netloc.casefold() not in {
            "linkedin.com",
            "www.linkedin.com",
        }
        or not parsed.path.startswith("/jobs/view/")
    ):
        raise ValueError(
            "Enter a LinkedIn job URL in the form "
            "https://www.linkedin.com/jobs/view/..."
        )
    return normalized


def format_outreach_drafts(title: str, company: str) -> str:
    """Build editable, non-sending hiring-manager and referral drafts."""
    safe_title = title.strip() or "[Job title]"
    safe_company = company.strip() or "[Company]"
    return (
        "LINKEDIN OUTREACH DRAFTS - REVIEW AND PERSONALIZE BEFORE SENDING\n"
        "These are drafts only. This tool does not contact anyone.\n\n"
        "HIRING MANAGER / RECRUITER\n"
        f"Hi [Name], I came across the [{safe_title}] opening at "
        f"[{safe_company}] and was interested in [specific reason based on "
        "the job description]. My relevant experience includes [accurate "
        "example from your resume]. Would you be open to sharing what the "
        "team is looking for? Thank you.\n\n"
        "REFERRAL REQUEST\n"
        f"Hi [Name], I noticed the [{safe_title}] role at [{safe_company}]. "
        "I am considering applying and believe my background in [relevant, "
        "truthful skills or experience] may fit. If you feel comfortable "
        "after reviewing my profile, would you be willing to refer me? No "
        "worries if not. I can share my resume and the job link. Thank you.\n"
    )
