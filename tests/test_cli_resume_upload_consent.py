from pathlib import Path
import runpy
import sys

import pytest


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            ["--update-all-profiles"],
            "require --allow-resume-upload",
        ),
        (
            ["--run-all", "--allow-resume-upload"],
            "cannot be used with unattended workflows",
        ),
        (
            ["--headless-run", "--allow-resume-upload"],
            "cannot be used with unattended workflows",
        ),
        (
            ["--schedule", "--allow-resume-upload"],
            "cannot be used with unattended workflows",
        ),
    ],
)
def test_resume_upload_commands_require_safe_cli_consent(
    monkeypatch,
    capsys,
    arguments,
    message,
):
    main_path = Path(__file__).resolve().parents[1] / "main.py"
    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", *arguments],
    )

    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(main_path), run_name="__main__")

    assert error.value.code == 2
    assert message in capsys.readouterr().err
