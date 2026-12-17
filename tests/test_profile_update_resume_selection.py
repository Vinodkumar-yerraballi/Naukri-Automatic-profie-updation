import main


def test_profile_resume_selection_overrides_config_for_the_current_run(
    monkeypatch, tmp_path
):
    configured = {
        "resume_path": "data/resume.pdf",
        "update_profile_fields": True,
    }
    selected_resume = tmp_path / "candidate.pdf"
    selected_paths = []

    def select_resume(initial_path):
        selected_paths.append(initial_path)
        return selected_resume

    monkeypatch.setattr(main, "select_resume_pdf", select_resume)

    selected_config, resume_path = main._select_profile_resume(configured)

    assert selected_paths == ["data/resume.pdf"]
    assert resume_path == str(selected_resume)
    assert selected_config == {
        "resume_path": str(selected_resume),
        "update_profile_fields": True,
    }
    assert configured["resume_path"] == "data/resume.pdf"
