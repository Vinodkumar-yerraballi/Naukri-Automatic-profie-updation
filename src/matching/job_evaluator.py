from src.matching.role_matcher import RoleMatcher
from src.matching.skill_matcher import SkillMatcher
from src.matching.experience_matcher import ExperienceMatcher
from src.matching.location_matcher import LocationMatcher
from src.matching.job_scorer import JobScorer
from src.matching.education_matcher import EducationMatcher
from src.matching.freshness_matcher import FreshnessMatcher


class JobEvaluator:
    """
    Evaluates a job against the candidate's profile
    and job preferences.
    """

    def __init__(
        self,
        candidate_skills: list,
        target_roles: list,
        preferred_locations: list,
        preferred_work_modes: list,
        candidate_min_experience: int = 0,
        candidate_max_experience: int = 2,
        candidate_education: list = None
    ):
        self.skill_matcher = SkillMatcher(candidate_skills)
        self.education_matcher = EducationMatcher(candidate_education or [])

        self.role_matcher = RoleMatcher(target_roles)

        self.location_matcher = LocationMatcher(
            preferred_locations,
            preferred_work_modes
        )

        self.experience_matcher = ExperienceMatcher(
            candidate_min_experience,
            candidate_max_experience
        )

        self.job_score = JobScorer()

        self.candidate_skills = candidate_skills
        self.freshness_matcher = FreshnessMatcher()
    def evaluate(self, job: dict) -> dict:
        """
        Evaluate a single job.
        """

        job_title = job.get("title", "")
        job_location = job.get("location", "")
        job_experience = job.get("experience", "")
        job_skills = job.get("skills", [])

        # Role Matching
        role_result = self.role_matcher.get_match_result(job_title)

        # Skill Matching
        skill_result = self.skill_matcher.get_match_result(job_skills)

        # Experience Matching
        experience_result = self.experience_matcher.get_match_result(
            job_experience
        )

        # Location Matching
        location_result = self.location_matcher.get_match_result(
            job_location
        )

        # education result
        education_result = self.education_matcher.get_match_result(
            job.get("education", [])

        )

        posted= job.get("posted", "")
        freshness_result = self.freshness_matcher.get_match_result(posted)  
        freshness_score = freshness_result["score"]

        # Convert boolean matches into percentages
        role_score = 100 if role_result["match"] else 0
        experience_score = 100 if experience_result["match"] else 0
        location_score = 100 if location_result["match"] else 0

        skill_score = skill_result["match_percentage"]

        # ---------------------------------------------------------
        # If technical skills are available, include skill score.
        # If no technical skills were extracted, use a neutral
        # skill score of 50 instead of giving the job a perfect
        # skill score.
        # ---------------------------------------------------------
        if skill_score is None:
            skill_score = 50

        score_components = [
            {
                "factor": "Role",
                "score": role_score,
                "weight": self.job_score.role_weight,
            },
            {
                "factor": "Skills",
                "score": skill_score,
                "weight": self.job_score.skill_weight,
            },
            {
                "factor": "Experience",
                "score": experience_score,
                "weight": self.job_score.experience_weight,
            },
            {
                "factor": "Location",
                "score": location_score,
                "weight": self.job_score.location_weight,
            },
            {
                "factor": "Education",
                "score": education_result["score"],
                "weight": self.job_score.education_weight,
            },
            {
                "factor": "Freshness",
                "score": freshness_score,
                "weight": self.job_score.freshness_weight,
            },
        ]
        score_breakdown = [
            component
            for component in score_components
            if component["score"] is not None
        ]

        final_score = self.job_score.calculate_score(
            role_match=role_score,
            skill_match=skill_score,
            location_match=location_score,
            experience_match=experience_score,
            education_match=education_result["score"],
            freshness_match=freshness_score
        )

        matching_reasons = []
        if role_result["match"]:
            matching_reasons.append(
                f"Target role matched: {role_result['matched_role']}."
            )
        else:
            matching_reasons.append("No configured target role matched.")

        if skill_result["match_percentage"] is None:
            matching_reasons.append(
                "No job skills were detected; the scoring engine used its "
                "neutral 50% skills component."
            )
        else:
            matching_reasons.append(
                f"Skills: {len(skill_result['matched_skills'])} matched, "
                f"{len(skill_result['missing_skills'])} missing "
                f"({skill_result['match_percentage']}%)."
            )

        if experience_result["job_min_experience"] is None:
            matching_reasons.append(
                "Experience requirement was not detected; the evaluator "
                "records this component as no match."
            )
        elif experience_result["match"]:
            matching_reasons.append(
                "Experience requirement fits the candidate range "
                f"({experience_result['candidate_min_experience']}-"
                f"{experience_result['candidate_max_experience']} years)."
            )
        else:
            matching_reasons.append(
                "Experience requirement is outside the candidate range "
                f"({experience_result['candidate_min_experience']}-"
                f"{experience_result['candidate_max_experience']} years)."
            )

        if not job_location:
            matching_reasons.append(
                "Job location was not specified; the evaluator records no "
                "location match."
            )
        elif location_result["match"]:
            matching_reasons.append(
                "Location preference matched: "
                f"{location_result['matched_location']}."
            )
        else:
            matching_reasons.append(
                "Job location does not match configured location or "
                "work-mode preferences."
            )

        if education_result["score"] is None:
            matching_reasons.append(
                "Education requirement was not specified and was omitted "
                "from the score."
            )
        elif education_result["matched_qualifications"]:
            matching_reasons.append(
                "Education matched: "
                + ", ".join(education_result["matched_qualifications"])
                + "."
            )
        else:
            matching_reasons.append(
                "No candidate education matched the job requirements."
            )

        if freshness_score is None:
            matching_reasons.append(
                "Posting freshness was unavailable and was omitted from "
                "the score."
            )
        else:
            matching_reasons.append(
                f"Posting freshness component: {freshness_score}%."
            )

        return {
            "job_title": job_title,
            "location": job_location,
            "experience": job_experience,
            "role_match": role_result,
            "skill_match": skill_result,
            "experience_match": experience_result,
            "location_match": location_result,
            "final_score": final_score,
            "education_match": education_result,
            "freshness_match": freshness_result,
            "freshness_score": freshness_score,
            "score_breakdown": score_breakdown,
            "matching_reasons": matching_reasons,
            "score_category": self.job_score.get_score_category(
                final_score
            )
        }