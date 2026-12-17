import sys
from types import ModuleType

import pytest

from src.profile.resume_file_picker import select_resume_pdf


class FakeRoot:
    def __init__(self):
        self.withdrawn = False
        self.destroyed = False

    def withdraw(self):
        self.withdrawn = True

    def destroy(self):
        self.destroyed = True


def install_fake_tkinter(monkeypatch, selection):
    root = FakeRoot()
    tkinter = ModuleType("tkinter")
    filedialog = ModuleType("tkinter.filedialog")
    tkinter.Tk = lambda: root
    tkinter.filedialog = filedialog
    filedialog.askopenfilename = lambda **kwargs: selection
    monkeypatch.setitem(sys.modules, "tkinter", tkinter)
    monkeypatch.setitem(sys.modules, "tkinter.filedialog", filedialog)
    return root, filedialog


def test_select_resume_pdf_returns_chosen_pdf_and_closes_dialog(
    monkeypatch, tmp_path
):
    data_directory = tmp_path / "data"
    data_directory.mkdir()
    selected_resume = tmp_path / "latest.pdf"
    selected_resume.write_bytes(b"%PDF-1.7")
    root, filedialog = install_fake_tkinter(
        monkeypatch, str(selected_resume)
    )
    dialog_options = {}
    filedialog.askopenfilename = lambda **kwargs: (
        dialog_options.update(kwargs) or str(selected_resume)
    )

    result = select_resume_pdf(data_directory / "resume.pdf")

    assert result == selected_resume.resolve()
    assert root.withdrawn
    assert root.destroyed
    assert dialog_options["initialdir"] == str(data_directory)
    assert dialog_options["filetypes"] == [("PDF resumes", "*.pdf")]


def test_select_resume_pdf_cancel_stops_update(monkeypatch, tmp_path):
    root, _ = install_fake_tkinter(monkeypatch, "")

    with pytest.raises(RuntimeError, match="selection was cancelled"):
        select_resume_pdf(tmp_path / "resume.pdf")

    assert root.destroyed


def test_select_resume_pdf_rejects_non_pdf_extension(monkeypatch, tmp_path):
    selected_resume = tmp_path / "resume.docx"
    install_fake_tkinter(monkeypatch, str(selected_resume))

    with pytest.raises(ValueError, match="Select a PDF resume"):
        select_resume_pdf(tmp_path / "resume.pdf")
