import pytest

from src.extraction.resume_parser import read_resume


def test_read_resume_rejects_non_pdf_file_with_pdf_extension(tmp_path):
    resume_path = tmp_path / "resume.pdf"
    resume_path.write_text(
        "Resume - VINOD KUMAR YERRABALLI", encoding="utf-8"
    )

    with pytest.raises(
        ValueError,
        match=r"not a PDF.*Export the resume as a text-based PDF",
    ):
        read_resume(resume_path)


def test_read_resume_still_accepts_plain_text_resume(tmp_path):
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text("Python and SQL", encoding="utf-8")

    assert read_resume(resume_path) == "Python and SQL"
