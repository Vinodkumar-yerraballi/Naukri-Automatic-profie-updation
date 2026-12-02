import yaml

from src.config.config_manager import ConfigManager
from src.profile.profile_updater import ProfileManager


def test_config_manager_loads_preferences_from_configured_path(tmp_path):
    config_path = tmp_path / "preferences.yaml"
    config_path.write_text(
        yaml.safe_dump({
            "job_search": {"roles": ["Data Analyst"]},
            "matching": {"minimum_score": 72.5, "skill_weight": 40},
            "resume_tailoring": {"enabled": False},
        }),
        encoding="utf-8",
    )

    config = ConfigManager(str(config_path))

    assert config.get_job_search_config() == {
        "roles": ["Data Analyst"],
    }
    assert config.get_minimum_score() == 72.5
    assert config.get_score_weights()["skill_weight"] == 40
    assert config.get_resume_tailoring_config() == {"enabled": False}


def test_profile_manager_loads_candidate_data_from_configured_path(tmp_path):
    profile_path = tmp_path / "profile.yaml"
    profile_path.write_text(
        yaml.safe_dump({
            "candidate": {"name": "Test Candidate"},
            "target_roles": ["Data Analyst"],
            "skills": {"technical": ["Python", "SQL"]},
            "education": "Test degree",
        }),
        encoding="utf-8",
    )
    profile = ProfileManager(str(profile_path))

    assert profile.load_profile()["candidate"]["name"] == "Test Candidate"
    assert profile.get_target_roles() == ["Data Analyst"]
    assert profile.get_all_skills() == ["Python", "SQL"]
    assert profile.get_education() == ["Test degree"]
