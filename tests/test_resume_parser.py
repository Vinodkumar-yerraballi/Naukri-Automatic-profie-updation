import pytest

from src.extraction.resume_parser import read_resume


def test_read_resume_rejects_non_pdf_file_with_pdf_extension(tmp_path):
    resume_path = tmp_path / "resume.pdf"
    resume_path.write_text(
        "Resume - Test Candidate", encoding="utf-8"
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


def test_read_resume_extracts_text_from_docx(tmp_path):
    from docx import Document

    resume_path = tmp_path / "resume.docx"
    document = Document()
    document.add_paragraph("Python Developer")
    document.add_paragraph("Python and SQL")
    document.save(resume_path)

    assert read_resume(resume_path) == "Python Developer\nPython and SQL"
