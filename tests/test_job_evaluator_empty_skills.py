from src.matching import job_scorer
from src.matching.job_evaluator import JobEvaluator


class _ConfigManagerStub:
    def get_score_weights(self):
        return {
            "role_weight": 25,
            "skill_weight": 30,
            "experience_weight": 20,
            "location_weight": 10,
            "education_weight": 5,
            "freshness_weight": 5,
            "salary_weight": 5,
        }


def test_evaluator_uses_neutral_skill_score_when_job_has_no_skills(
    monkeypatch,
):
    monkeypatch.setattr(job_scorer, "ConfigManager", _ConfigManagerStub)
    evaluator = JobEvaluator(
        candidate_skills=["Python", "SQL", "Power BI"],
        target_roles=["Data Analyst"],
        preferred_locations=["Remote"],
        preferred_work_modes=["Remote"],
        candidate_min_experience=0,
        candidate_max_experience=2,
    )

    result = evaluator.evaluate({
        "title": "Data Analyst",
        "location": "Remote",
        "experience": "0-2 years",
        "skills": [],
    })

    assert result["skill_match"]["match_percentage"] is None
    assert result["skill_match"]["matched_skills"] == []
    assert result["skill_match"]["missing_skills"] == []
    assert {
        "factor": "Skills",
        "score": 50,
        "weight": 30,
    } in result["score_breakdown"]
    assert any(
        "neutral 50% skills component" in reason
        for reason in result["matching_reasons"]
    )
