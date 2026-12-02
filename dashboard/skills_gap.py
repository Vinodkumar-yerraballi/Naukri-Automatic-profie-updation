"""Evidence-based skill frequency and candidate gap analysis."""

from collections import Counter
import re
from typing import Any


def skills_gap_analysis(
    jobs: list[dict[str, Any]],
    candidate_skills: Any,
    target_roles: Any = None,
) -> dict[str, Any]:
    """Compare profile skills with skills found in collected job records."""
    candidate_names = _unique_values(candidate_skills)
    candidate_skill_set = {skill.casefold() for skill in candidate_names}
    roles = _unique_values(target_roles)
    if roles:
        from src.matching.role_matcher import RoleMatcher

        role_matcher = RoleMatcher(roles)
    else:
        role_matcher = None

    requested_per_job: Counter[str] = Counter()
    target_role_requested_per_job: Counter[str] = Counter()
    requested_per_role: dict[str, Counter[str]] = {
        role: Counter() for role in roles
    }
    display_names: dict[str, str] = {}
    jobs_with_skill_data = 0
    target_role_jobs_with_skill_data = 0
    for job in jobs:
        job_skills = _job_skill_names(job)
        if not job_skills:
            continue
        jobs_with_skill_data += 1
        skill_keys = [skill.casefold() for skill in job_skills]
        requested_per_job.update(skill_keys)
        for skill_key, skill in zip(skill_keys, job_skills):
            display_names.setdefault(skill_key, skill)

        title = str(job.get("title") or "")
        if not role_matcher or not role_matcher.match_role(title):
            continue
        target_role_jobs_with_skill_data += 1
        target_role_requested_per_job.update(skill_keys)
        folded_title = title.casefold()
        matched_roles = [
            role for role in roles if role.casefold() in folded_title
        ]
        for role in matched_roles:
            requested_per_role[role].update(skill_keys)

    all_skill_keys = list(requested_per_job)
    all_skill_keys.extend(
        skill.casefold()
        for skill in candidate_names
        if skill.casefold() not in requested_per_job
    )
    for skill in candidate_names:
        display_names.setdefault(skill.casefold(), skill)

    skill_rows = [
        {
            "Skill": display_names[key],
            "Jobs requesting skill": requested_per_job.get(key, 0),
            "In candidate profile": key in candidate_skill_set,
            "Target-role jobs requesting skill": (
                target_role_requested_per_job.get(key, 0)
            ),
        }
        for key in all_skill_keys
    ]
    skill_rows.sort(key=lambda row: -row["Jobs requesting skill"])
    candidate_rows = [
        {
            "Skill": display_names[skill.casefold()],
            "Jobs requesting skill": requested_per_job.get(
                skill.casefold(), 0
            ),
            "Target-role jobs requesting skill": (
                target_role_requested_per_job.get(skill.casefold(), 0)
            ),
        }
        for skill in candidate_names
    ]
    missing_rows = [
        row for row in skill_rows
        if row["Jobs requesting skill"] and not row["In candidate profile"]
    ]
    target_role_rows = []
    for role in roles:
        role_skills = requested_per_role[role]
        for skill_key, count in role_skills.most_common():
            target_role_rows.append(
                {
                    "Target role": role,
                    "Skill": display_names[skill_key],
                    "Jobs requesting skill": count,
                    "In candidate profile": (
                        skill_key in candidate_skill_set
                    ),
                }
            )

    if roles:
        priority_counts = target_role_requested_per_job
        evidence_basis = "configured target-role jobs"
    else:
        priority_counts = requested_per_job
        evidence_basis = "all selected collected jobs"
    prioritized_missing = [
        row for row in missing_rows
        if priority_counts.get(row["Skill"].casefold(), 0)
    ]
    prioritized_missing.sort(
        key=lambda row: (
            -priority_counts[row["Skill"].casefold()],
            -row["Jobs requesting skill"],
            row["Skill"].casefold(),
        )
    )
    learning_priorities = [
        {
            "Priority": index,
            "Skill": row["Skill"],
            "Jobs requesting skill": row["Jobs requesting skill"],
            "Target-role jobs requesting skill": (
                row["Target-role jobs requesting skill"]
            ),
        }
        for index, row in enumerate(prioritized_missing, start=1)
    ]

    return {
        "skills": skill_rows,
        "candidate_skills": candidate_rows,
        "missing_skills": missing_rows,
        "target_role_skills": target_role_rows,
        "learning_priorities": learning_priorities,
        "target_roles": roles,
        "jobs_analyzed": len(jobs),
        "jobs_with_skill_data": jobs_with_skill_data,
        "target_role_jobs_with_skill_data": target_role_jobs_with_skill_data,
        "evidence_basis": evidence_basis,
    }


def skills_gap_summary(
    jobs: list[dict[str, Any]],
    candidate_skills: Any,
) -> list[dict[str, Any]]:
    """Return observed job skill counts using the original summary shape."""
    return [
        {
            "Skill": row["Skill"],
            "Jobs requesting skill": row["Jobs requesting skill"],
            "In candidate profile": row["In candidate profile"],
        }
        for row in skills_gap_analysis(jobs, candidate_skills)["skills"]
        if row["Jobs requesting skill"] > 0
    ]


def _job_skill_names(job: dict[str, Any]) -> list[str]:
    raw_skills = job.get("skills") or ""
    if isinstance(raw_skills, str):
        skills = re.split(r"[,;\n]", raw_skills)
    else:
        skills = _flatten_skills(raw_skills)
    extracted = _unique_values(skills)
    if extracted:
        return extracted

    description = str(job.get("description") or "").strip()
    if not description:
        return []
    from src.extraction.jd_extractor import JDExtractor

    return _unique_values(
        JDExtractor(description).extract_skills()["technical_skills"]
    )


def _unique_values(value: Any) -> list[str]:
    if isinstance(value, str):
        values = re.split(r"[,;\n]", value)
    else:
        values = _flatten_skills(value)
    result = []
    seen = set()
    for item in values:
        text = str(item).strip()
        key = text.casefold()
        if key and key not in seen:
            seen.add(key)
            result.append(text)
    return result


def _flatten_skills(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [
            skill
            for group in value.values()
            for skill in _flatten_skills(group)
        ]
    if isinstance(value, (list, tuple, set)):
        return [
            skill
            for item in value
            for skill in _flatten_skills(item)
        ]
    if isinstance(value, str):
        return [value]
    return []
