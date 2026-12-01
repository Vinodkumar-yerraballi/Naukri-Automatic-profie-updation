from pathlib import Path


def select_resume_pdf(initial_path: str | Path) -> Path:
    """Open a native file picker and return the selected PDF resume."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as error:
        raise RuntimeError(
            "The resume file picker is unavailable because Tkinter could "
            "not be imported. Enable Tkinter or configure a valid PDF path."
        ) from error

    configured_path = Path(initial_path).expanduser()
    initial_directory = configured_path.parent
    if not initial_directory.is_dir():
        initial_directory = Path.cwd()

    root = tk.Tk()
    try:
        root.withdraw()
        selected_path = filedialog.askopenfilename(
            parent=root,
            title="Select the PDF resume for your profile update",
            initialdir=str(initial_directory),
            filetypes=[("PDF resumes", "*.pdf")],
        )
    finally:
        root.destroy()

    if not selected_path:
        raise RuntimeError(
            "Resume selection was cancelled; the profile update "
            "was not started."
        )

    resume_path = Path(selected_path).expanduser()
    if resume_path.suffix.lower() != ".pdf":
        raise ValueError("Select a PDF resume for the profile update.")
    return resume_path.resolve()
