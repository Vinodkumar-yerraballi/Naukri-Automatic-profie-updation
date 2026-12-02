import json

import pytest
import yaml

import main


def test_setup_creates_config_without_overwriting_existing_files(
    tmp_path,
    monkeypatch,
):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    existing_profile = config_dir / "profile.yaml"
    existing_profile.write_text("candidate:\n  name: Existing\n", encoding="utf-8")
    existing_preferences = config_dir / "job_preferences.yaml"
    existing_preferences.write_text("custom: true\n", encoding="utf-8")

    answers = iter(["", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    main.run_setup(config_dir)

    assert existing_profile.read_text(encoding="utf-8") == (
        "candidate:\n  name: Existing\n"
    )
    assert existing_preferences.read_text(encoding="utf-8") == (
        "custom: true\n"
    )
    sources = json.loads(
        (config_dir / "job_sources.json").read_text(encoding="utf-8")
    )
    assert sources["sources"] == {
        "naukri": True,
        "instahyre": True,
        "foundit": True,
        "shine": True,
        "company_careers": False,
    }
    careers = json.loads(
        (config_dir / "company_careers.json").read_text(encoding="utf-8")
    )
    assert careers["companies"] == []


def test_setup_initializes_minimal_profile_and_safe_preferences(
    tmp_path,
    monkeypatch,
):
    config_dir = tmp_path / "config"
    answers = iter([
        "A Candidate",
        "Data Analyst, Python Developer",
        "Python, SQL",
        "BSc Computer Science",
        "Remote, Bengaluru",
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    main.run_setup(config_dir)

    profile = yaml.safe_load(
        (config_dir / "profile.yaml").read_text(encoding="utf-8")
    )
    preferences = yaml.safe_load(
        (config_dir / "job_preferences.yaml").read_text(encoding="utf-8")
    )
    assert profile["candidate"]["name"] == "A Candidate"
    assert profile["target_roles"] == ["Data Analyst", "Python Developer"]
    assert profile["skills"]["technical"] == ["Python", "SQL"]
    assert preferences["job_search"]["locations"] == [
        "Remote",
        "Bengaluru",
    ]
    assert preferences["application"]["auto_apply"] is False
    assert preferences["resume_tailoring"]["enabled"] is False
    assert preferences["resume_tailoring"][
        "upload_best_draft_to_profiles"
    ] is False


def test_run_all_continues_after_source_failure_and_writes_summary(
    tmp_path,
    monkeypatch,
):
    source_config = tmp_path / "job_sources.json"
    source_config.write_text(
        json.dumps({
            "sources": {
                "naukri": True,
                "instahyre": True,
                "foundit": False,
                "shine": True,
                "company_careers": False,
            }
        }),
        encoding="utf-8",
    )
    summary_path = tmp_path / "run_all.json"

    class ConfigManager:
        def get_job_search_config(self):
            return {"roles": ["Data Analyst"]}

        def get_minimum_score(self):
            return 75

    class ProfileManager:
        def __init__(self, _path):
            pass

        def load_profile(self):
            return {"candidate": {"name": "Test"}}

        def get_all_skills(self):
            return ["Python"]

        def get_target_roles(self):
            return ["Data Analyst"]

        def get_education(self):
            return []

    class JobRepository:
        def get_all_jobs(self):
            return [
                {"job_url": "https://example.com/1", "match_score": 80},
                {"job_url": "https://example.com/2", "match_score": 70},
            ]

    ran = []

    def fail_naukri(**kwargs):
        ran.append(("naukri", kwargs))
        raise RuntimeError("Naukri unavailable")

    def pass_instahyre(**kwargs):
        ran.append(("instahyre", kwargs))

    def pass_shine(**kwargs):
        ran.append(("shine", kwargs))

    monkeypatch.setattr(main, "ConfigManager", ConfigManager)
    monkeypatch.setattr(main, "ProfileManager", ProfileManager)
    monkeypatch.setattr(main, "JobRepository", JobRepository)
    monkeypatch.setattr(main, "main", fail_naukri)
    monkeypatch.setattr(main, "run_instahyre_search", pass_instahyre)
    monkeypatch.setattr(main, "run_shine_search", pass_shine)
    monkeypatch.setattr(main, "export_jobs", lambda: "tracker.xlsx")

    summary = main.run_all_workflow(source_config, summary_path)
    saved = json.loads(summary_path.read_text(encoding="utf-8"))

    assert ran[0] == (
        "naukri",
        {
            "run_review": False,
            "headless": True,
            "update_profiles": False,
            "raise_errors": True,
        },
    )
    assert ran[1] == ("instahyre", {"headless": True})
    assert ran[2] == (
        "shine",
        {"headless": True, "allow_upload": False},
    )
    assert summary["overall_status"] == "partial"
    assert [source["status"] for source in summary["sources"][:4]] == [
        "failed",
        "succeeded",
        "disabled",
        "succeeded",
    ]
    assert all(
        source["status"] == "disabled"
        for source in summary["sources"][4:]
    )
    assert saved["applications_submitted"] is False
    assert saved["resume_uploads"] is False
    assert saved["database"]["total_jobs"] == 2
    assert saved["database"]["jobs_at_or_above_match_threshold"] == 1
    assert saved["exports"][0]["status"] == "succeeded"


def test_run_all_rejects_missing_source_config(tmp_path):
    with pytest.raises(FileNotFoundError, match="--setup"):
        main.run_all_workflow(tmp_path / "missing.json", tmp_path / "summary.json")
