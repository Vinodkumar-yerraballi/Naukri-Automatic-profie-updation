from difflib import SequenceMatcher
from pathlib import Path
import re
from urllib.parse import quote_plus, urlencode, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


class NaukriBrowser:
    """
    Browser-based Naukri job collector.

    Responsibilities:
    - Open Naukri
    - Search for jobs
    - Read visible job listings
    - Return normalized job information

    CAPTCHA/OTP/security challenges require manual action.
    """

    DESCRIPTION_CONTAMINATION_MARKERS = (
        "resdexai",
        "go to review page",
        "job posting form filled",
        "no profiles saved for later",
    )

    def __init__(self, headless: bool = False):
        self.headless = headless
        self.browser = None
        self.page = None
        self.playwright = None

    def start(self):
        """Start the Playwright browser."""

        self.playwright = sync_playwright().start()

        self.browser = self.playwright.chromium.launch(
            headless=self.headless
        )

        self.page = self.browser.new_page(
            viewport={
                "width": 1440,
                "height": 900
            }
        )

    def start_persistent(self, user_data_dir: str | Path):
        """Start Chromium with a persistent local browser session."""
        profile_dir = Path(user_data_dir)
        profile_dir.mkdir(parents=True, exist_ok=True)
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir.resolve()),
            headless=self.headless,
            viewport={"width": 1440, "height": 900},
        )
        pages = self.browser.pages
        self.page = pages[0] if pages else self.browser.new_page()

    def open_naukri(self):
        """Open the Naukri website."""

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        self.page.goto(
            "https://www.naukri.com/",
            wait_until="domcontentloaded",
            timeout=60000
        )

    def setup_naukri_login(self):
        """Open Naukri's login page for a user to sign in manually."""
        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start_persistent() first."
            )
        self.page.goto(
            "https://www.naukri.com/nlogin/login",
            wait_until="domcontentloaded",
            timeout=60000,
        )

    def update_profile_resume(self, resume_path: str | Path) -> None:
        """Upload a resume to the signed-in Naukri profile and verify it."""
        if self.page is None:
            raise RuntimeError("Browser is not started.")

        resume = Path(resume_path).resolve()
        if not resume.is_file():
            raise FileNotFoundError(f"Resume file not found: {resume}")

        self.page.goto(
            "https://www.naukri.com/mnjuser/profile",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        self.page.wait_for_timeout(2000)

        if self.detect_security_challenge():
            raise RuntimeError(
                "Naukri requested a security check. Complete it manually "
                "and run the profile update again."
            )

        current_url = self.page.url.lower()
        page_text = self.page.locator("body").inner_text().lower()
        if "login" in current_url or "login to naukri" in page_text:
            raise RuntimeError(
                "Naukri is not signed in in the saved browser profile. "
                "Run `python main.py --setup-naukri-session` and sign in "
                "manually."
            )

        upload_control = self.page.locator(
            "input[type='file'][accept*='.pdf']"
        )
        if upload_control.count() == 0:
            upload_link = self.page.get_by_text(
                re.compile(r"upload resume|update resume", re.IGNORECASE)
            )
            if upload_link.count() > 0:
                upload_link.first.click(timeout=10000)
                self.page.wait_for_timeout(1000)
            upload_control = self.page.locator("input[type='file']")

        if upload_control.count() == 0:
            raise RuntimeError(
                "Could not find the resume upload control on the Naukri "
                "profile page; no file was uploaded."
            )

        upload_control.first.set_input_files(str(resume))
        self.page.wait_for_timeout(2000)

        save_button = self.page.locator(
            "input[type='button'][value*='resume' i], "
            "input[type='submit'][value*='resume' i], "
            "button[aria-label*='resume' i], "
            "button:has-text('resume')"
        )
        if save_button.count() > 0 and save_button.first.is_visible():
            save_button.first.click(timeout=10000)

        self.page.wait_for_timeout(5000)
        confirmation_text = self.page.locator("body").inner_text().lower()
        success_phrases = (
            "resume uploaded",
            "resume updated",
            "successfully uploaded",
            "successfully updated",
        )
        if (
            resume.name.lower() not in confirmation_text
            and not any(
                phrase in confirmation_text for phrase in success_phrases
            )
        ):
            raise RuntimeError(
                "The profile page did not confirm the resume upload. "
                "Check your Naukri profile manually before retrying."
            )

    def update_profile_fields(self, proposal: dict) -> list[str]:
        """Update selected resume-supported Naukri profile sections."""
        if self.page is None:
            raise RuntimeError("Browser is not started.")

        data = proposal.get("data")
        if not isinstance(data, dict):
            raise ValueError("The profile proposal has no valid data object.")
        proposed_sections = proposal.get(
            "sections",
            ["headline", "skills", "projects"],
        )
        if not isinstance(proposed_sections, list):
            raise ValueError("The profile proposal sections must be a list.")
        sections = set(proposed_sections)

        self.page.goto(
            "https://www.naukri.com/mnjuser/profile",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        self.page.wait_for_timeout(2000)
        if self.detect_security_challenge():
            raise RuntimeError(
                "Naukri requested a security check. Complete it manually "
                "and run the profile update again."
            )
        if "login" in self.page.url.lower():
            raise RuntimeError(
                "Naukri is not signed in. Run "
                "`python main.py --setup-naukri-session` first."
            )

        changed = []
        failures = []
        for section, updater, value in (
            ("headline", self._update_naukri_headline, data.get("headline")),
            ("skills", self._update_naukri_skills, data.get("skills", [])),
            (
                "employment",
                self._update_naukri_employment,
                data.get("employment", []),
            ),
            ("projects", self._update_naukri_projects, data.get("projects", [])),
        ):
            if section not in sections:
                continue
            self._dismiss_naukri_modal()
            try:
                if updater(value):
                    changed.append(section)
            except (PlaywrightError, RuntimeError, ValueError) as error:
                failures.append(
                    f"{section}: {type(error).__name__}: {error}"
                )
                self._dismiss_naukri_modal()
        self._dismiss_naukri_modal()
        if failures:
            raise RuntimeError(
                "Some Naukri profile fields could not be updated: "
                + "; ".join(failures)
            )
        return changed

    def _update_naukri_employment(self, employment: object) -> bool:
        if not isinstance(employment, list):
            raise ValueError("Proposed employment must be a list.")
        entries = [
            item
            for item in employment
            if isinstance(item, dict)
            and isinstance(item.get("title"), str)
            and item["title"].strip()
            and isinstance(item.get("company"), str)
            and item["company"].strip()
        ]
        if not entries:
            return False

        self._open_naukri_section("Employment")
        card = self._naukri_section_card("Employment")
        existing_rows = card.locator("[class*='emp-list']")
        changed = False
        for entry in entries:
            self._dismiss_naukri_modal()
            title = entry["title"].strip()
            company = entry["company"].strip()
            start_date = entry.get("start_date")
            matching_row = next(
                (
                    existing_rows.nth(index)
                    for index in range(existing_rows.count())
                    if self._naukri_employment_matches(
                        title,
                        company,
                        start_date,
                        existing_rows.nth(index),
                    )
                ),
                None,
            )
            if matching_row is not None:
                # JobRight-style: the role already exists. Open its editor and
                # update only the fields that differ - keywords (skills) and
                # project/role bullet points. If they already match, leave it.
                if self._reconcile_naukri_employment_row(matching_row, entry):
                    changed = True
                continue

            start_year, start_month = self._naukri_date_parts(start_date)
            end_year, end_month = self._naukri_date_parts(
                entry.get("end_date")
            )
            role_skills = self._clean_naukri_skills(entry.get("skills"))
            employment_type = entry.get("employment_type")
            is_current = entry.get("is_current")
            if (
                not start_year
                or not start_month
                or not isinstance(is_current, bool)
                or not isinstance(employment_type, str)
                or not employment_type.strip()
                or (not is_current and (not end_year or not end_month))
                or is_current
            ):
                print(
                    "Naukri left an unmatched employment entry unchanged "
                    f"for '{title}' at '{company}': the form requires "
                    "complete resume-supported dates, employment type, and "
                    "current status. New current roles are left unchanged "
                    "because the resume does not provide Naukri's required "
                    "notice period."
                )
                continue

            add_button = card.locator("[class*='add-link']")
            if add_button.count() != 1:
                raise RuntimeError(
                    "Naukri's Add employment control could not be identified."
                )
            add_button.click(timeout=10000)

            title_field = self._wait_for_naukri_editor_field(
                "#FIELD_SUGGESTER_CURRENT_JOB_TITLE",
                "Naukri's employment title field was not found.",
            )
            company_field = self._wait_for_naukri_editor_field(
                "#FIELD_SUGGESTER_CURRENT_COMPANY_NAME",
                "Naukri's employment company field was not found.",
            )

            try:
                title_field.fill(title)
                company_field.fill(company)

                description = entry.get("description")
                if isinstance(description, str) and description.strip():
                    description_field = self._wait_for_naukri_editor_field(
                        "#FIELD_GPT_TEXTAREA_EDIT",
                        "Naukri's employment description field was not found.",
                    )
                    description_field.fill(description.strip())

                self._select_naukri_date(
                    "#FIELD-PROFILE-DURATION-startYearFor",
                    start_year,
                )
                self._select_naukri_date(
                    "#FIELD-PROFILE-DURATION-startMonthFor",
                    start_month,
                )

                radio_id = (
                    "FIELD_CURRENT_EMPLOYMENT-yes"
                    if is_current
                    else "FIELD_CURRENT_EMPLOYMENT-no"
                )
                radio_label = self.page.locator(f"label[for='{radio_id}']")
                radio = self.page.locator(f"#{radio_id}")
                if radio_label.count() != 1 or radio.count() != 1:
                    raise RuntimeError(
                        "Naukri's current-employment control was not found."
                    )
                radio_label.click(timeout=5000)
                if not radio.is_checked():
                    raise RuntimeError(
                        "Naukri did not apply the proposed current-employment "
                        "status."
                    )

                if not is_current:
                    self._select_naukri_date(
                        "#FIELD-PROFILE-DURATION-endYearFor",
                        end_year,
                    )
                    self._select_naukri_date(
                        "#FIELD-PROFILE-DURATION-endMonthFor",
                        end_month,
                    )

                type_selectors = {
                    "full-time": "#FIELD_PROFILE_EMPLOYMENT_TYPE-F",
                    "full time": "#FIELD_PROFILE_EMPLOYMENT_TYPE-F",
                    "internship": "#FIELD_PROFILE_EMPLOYMENT_TYPE-I",
                }
                type_selector = type_selectors.get(
                    employment_type.strip().casefold()
                )
                type_control = (
                    self.page.locator(type_selector)
                    if type_selector
                    else self.page.locator("#unsupportedEmploymentType")
                )
                type_label = (
                    self.page.locator(f"label[for='{type_selector[1:]}']")
                    if type_selector
                    else self.page.locator("#unsupportedEmploymentTypeLabel")
                )
                if type_control.count() != 1 or type_label.count() != 1:
                    raise RuntimeError(
                        "Naukri does not expose the proposed employment type "
                        f"'{employment_type}'."
                    )
                type_label.click(timeout=5000)
                if not type_control.is_checked():
                    raise RuntimeError(
                        "Naukri did not apply the proposed employment type."
                    )

                skill_field = self.page.locator(
                    "#FIELD_PROFILE_KEY_SKILLS"
                )
                if role_skills and skill_field.count() == 1:
                    self._add_naukri_employment_skills(
                        skill_field,
                        role_skills,
                    )
                elif role_skills:
                    print(
                        "Naukri did not expose role-specific skills for this "
                        f"employment entry '{title}'; those skills were "
                        "left unchanged."
                    )

                save_button = self.page.get_by_role(
                    "button",
                    name="Save",
                    exact=True,
                )
                if save_button.count() != 1 or not save_button.is_enabled():
                    raise RuntimeError(
                        "Naukri kept the employment Save button disabled; "
                        "no work-history record was saved."
                    )
                self._save_naukri_editor(
                    "#FIELD_SUGGESTER_CURRENT_COMPANY_NAME"
                )
            except (PlaywrightError, RuntimeError, ValueError):
                self._close_naukri_editor()
                raise

            self.page.wait_for_timeout(300)
            updated_rows = card.locator("[class*='emp-list']")
            if not any(
                self._naukri_employment_matches(
                    title,
                    company,
                    start_date,
                    updated_rows.nth(index),
                )
                for index in range(updated_rows.count())
            ):
                raise RuntimeError(
                    "Naukri did not confirm the employment record for "
                    f"'{title}' at '{company}'."
                )
            changed = True
        return changed

    def _reconcile_naukri_employment_row(self, existing_row, entry: dict) -> bool:
        """Update an existing employment row's keywords and bullets only.

        Mirrors the JobRight workflow: when a role already exists on the
        profile, open its editor and update the key skills (keywords) and
        description (bullet points) only when they differ from the resume.
        Existing skills are preserved; missing ones are added. If the
        keywords and bullets already match, the row is left untouched.
        """
        self._dismiss_naukri_modal()
        edit_button = existing_row.locator(
            "[role='button'][class*='edit-icon']"
        )
        if edit_button.count() != 1:
            raise RuntimeError(
                "Naukri's employment edit control could not be identified."
            )
        edit_button.first.click(timeout=10000)
        self.page.wait_for_timeout(500)

        title_field = self._wait_for_naukri_editor_field(
            "#FIELD_SUGGESTER_CURRENT_JOB_TITLE",
            "Naukri's employment title field was not found.",
        )
        company_field = self._wait_for_naukri_editor_field(
            "#FIELD_SUGGESTER_CURRENT_COMPANY_NAME",
            "Naukri's employment company field was not found.",
        )
        description_field = self._wait_for_naukri_editor_field(
            "#FIELD_GPT_TEXTAREA_EDIT",
            "Naukri's employment description field was not found.",
        )
        skill_field = self.page.locator("#FIELD_PROFILE_KEY_SKILLS")

        proposed_skills = self._clean_naukri_skills(entry.get("skills"))
        proposed_description = entry.get("description")
        if not isinstance(proposed_description, str):
            proposed_description = ""

        existing_skills = set()
        if skill_field.count() == 1:
            existing_skills = {
                self._normalize_naukri_skill(text)
                for text in skill_field.locator(
                    "xpath=ancestor::div[contains(concat(' ', "
                    "normalize-space(@class), ' '), ' sWrap ')][1]"
                ).locator(".chipsContainer .chip").all_inner_texts()
                if text.strip()
            }
        existing_description = description_field.input_value().strip()

        skills_changed = False
        if proposed_skills:
            missing = [
                skill for skill in proposed_skills
                if self._normalize_naukri_skill(skill) not in existing_skills
            ]
            if missing and skill_field.count() == 1:
                self._add_naukri_employment_skills(skill_field, missing)
                skills_changed = True
            elif missing:
                print(
                    "Naukri did not expose role-specific skills in this "
                    "employment editor; those skills were left unchanged."
                )

        description_changed = False
        if proposed_description and existing_description != proposed_description:
            description_field.fill(proposed_description.strip())
            description_changed = True

        if not skills_changed and not description_changed:
            self._close_naukri_editor()
            return False

        try:
            self._save_naukri_editor(
                "#FIELD_SUGGESTER_CURRENT_JOB_TITLE"
            )
        except (PlaywrightError, RuntimeError, ValueError):
            self._close_naukri_editor()
            raise
        return True

    @staticmethod
    def _clean_naukri_skills(skills: object) -> list[str]:
        if not isinstance(skills, list):
            return []
        return list(
            dict.fromkeys(
                skill.strip()
                for skill in skills
                if isinstance(skill, str) and skill.strip()
            )
        )

    @staticmethod
    def _normalize_naukri_employment_text(value: str) -> str:
        value = re.sub(r"\([^)]*\)|\[[^]]*\]", " ", value.casefold())
        return " ".join(re.sub(r"[^a-z0-9]+", " ", value).split())

    @classmethod
    def _naukri_employment_matches(
        cls,
        title: str,
        company: str,
        start_date: object,
        existing_row,
    ) -> bool:
        existing_title = existing_row.locator("[class*='emp-desg']")
        existing_company = existing_row.locator("[class*='emp-org']")
        existing_dates = existing_row.locator(
            "[class*='experienceType']"
        )
        if (
            existing_title.count() != 1
            or existing_company.count() != 1
            or existing_dates.count() != 1
        ):
            return False

        title_value = cls._normalize_naukri_employment_text(title)
        existing_title_value = cls._normalize_naukri_employment_text(
            existing_title.inner_text()
        )
        company_value = cls._normalize_naukri_employment_text(company)
        existing_company_value = cls._normalize_naukri_employment_text(
            existing_company.inner_text()
        )
        if (
            not title_value
            or not existing_title_value
            or not company_value
            or not existing_company_value
            or SequenceMatcher(
                None,
                title_value,
                existing_title_value,
            ).ratio()
            < 0.65
            or SequenceMatcher(
                None,
                company_value,
                existing_company_value,
            ).ratio()
            < 0.85
        ):
            return False

        proposed_year, proposed_month = cls._naukri_date_parts(start_date)
        existing_year, existing_month = cls._naukri_date_parts(
            existing_dates.inner_text()
        )
        if not proposed_year or not existing_year:
            return title_value == existing_title_value
        return proposed_year == existing_year and (
            not proposed_month
            or not existing_month
            or proposed_month.casefold() == existing_month.casefold()
        )

    def _select_naukri_date(
        self,
        field_selector: str,
        value: str | None,
    ) -> None:
        if not value:
            raise ValueError(
                f"Naukri's date value for {field_selector} is missing."
            )
        field = self.page.locator(field_selector)
        if field.count() != 1:
            raise RuntimeError(
                f"Naukri's date field {field_selector} was not found."
            )
        listbox_id = field.get_attribute("aria-controls")
        if not listbox_id:
            raise RuntimeError(
                f"Naukri's date field {field_selector} has no option list."
            )
        field.click(timeout=5000)
        options = self.page.locator(f"#{listbox_id} li")
        selected_option = None
        for option in options.all():
            option_text = option.inner_text().strip()
            if option_text.casefold() == value.casefold():
                selected_option = option
                break
        if selected_option is None:
            raise RuntimeError(
                f"Naukri did not offer '{value}' for {field_selector}."
            )
        selected_option.click(timeout=5000)
        if field.input_value().strip().casefold() != value.casefold():
            raise RuntimeError(
                f"Naukri did not select '{value}' for {field_selector}."
            )

    def _type_naukri_suggestion_query(self, field, value: str) -> None:
        maxlength = field.get_attribute("maxlength")
        try:
            input_limit = int(maxlength) if maxlength else 5
        except ValueError:
            input_limit = 5
        query = value.strip()[: max(1, min(5, input_limit))].rstrip()
        if not query:
            return
        field.fill("")
        field.press_sequentially(query, delay=35)
        self.page.wait_for_timeout(500)

    def _add_naukri_employment_skills(
        self,
        field,
        skills: list[str],
    ) -> None:
        if field.count() != 1:
            raise RuntimeError(
                "Naukri's employment key-skills field was not found."
            )
        chips = field.locator(
            "xpath=ancestor::div[contains(concat(' ', normalize-space(@class), "
            "' '), ' sWrap ')][1]"
        ).locator(".chipsContainer .chip")
        added = []
        for skill in skills:
            normalized_skill = self._normalize_naukri_skill(skill)
            current = {
                self._normalize_naukri_skill(text)
                for text in chips.all_inner_texts()
                if text.strip()
            }
            if normalized_skill in current:
                continue
            self._type_naukri_suggestion_query(field, skill)
            option = self._naukri_exact_suggestion(skill, field)
            if option is None:
                print(
                    f"Naukri did not offer an exact role-skill match for "
                    f"'{skill}'; it was skipped."
                )
                continue
            option.click(timeout=10000)
            self.page.wait_for_timeout(200)
            current = {
                self._normalize_naukri_skill(text)
                for text in chips.all_inner_texts()
                if text.strip()
            }
            if normalized_skill not in current:
                raise RuntimeError(
                    f"Naukri did not add the employment skill '{skill}'."
                )
            added.append(skill)
        if not added and not any(
            self._normalize_naukri_skill(text) in {
                self._normalize_naukri_skill(skill) for skill in skills
            }
            for text in chips.all_inner_texts()
        ):
            raise RuntimeError(
                "Naukri requires at least one exact, resume-supported "
                "employment skill; no skill was selected."
            )

    @staticmethod
    def _naukri_date_parts(value: object) -> tuple[str | None, str | None]:
        if not isinstance(value, str):
            return None, None
        year_match = re.search(r"\b(?:19|20)\d{2}\b", value)
        if not year_match:
            return None, None
        month_match = re.search(
            r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|"
            r"may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|"
            r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
            value,
            re.IGNORECASE,
        )
        month = month_match.group(1).title() if month_match else None
        return year_match.group(), month

    def _open_naukri_section(self, section: str) -> None:
        heading = self.page.locator(
            "[class*='widgetHead'] [class*='widgetTitle']"
        ).filter(has_text=section)
        try:
            heading.first.wait_for(state="visible", timeout=10000)
        except PlaywrightError as error:
            raise RuntimeError(
                f"Could not find Naukri's {section} profile section."
            ) from error
        if heading.count() == 0:
            raise RuntimeError(
                f"Could not find Naukri's {section} profile section."
            )
        card = self._naukri_section_card(section)
        card.wait_for(state="visible", timeout=10000)

    def _naukri_section_card(self, section: str):
        heading = self.page.locator(
            "[class*='widgetHead'] [class*='widgetTitle']"
        ).filter(has_text=section)
        try:
            heading.first.wait_for(state="visible", timeout=10000)
        except PlaywrightError as error:
            raise RuntimeError(
                f"Naukri's {section} section did not load."
            ) from error
        if heading.count() == 0:
            raise RuntimeError(
                f"Naukri's {section} section did not load."
            )
        return heading.first.locator(
            "xpath=ancestor::div[contains(@class, 'card')][1]"
        )

    def _dismiss_naukri_modal(self) -> None:
        dialogs = self.page.get_by_role("dialog")
        for _ in range(3):
            visible_dialog = next(
                (
                    dialogs.nth(index)
                    for index in range(dialogs.count())
                    if dialogs.nth(index).is_visible()
                ),
                None,
            )
            if visible_dialog is None:
                return
            self.page.keyboard.press("Escape")
            try:
                visible_dialog.wait_for(state="hidden", timeout=3000)
            except PlaywrightError as error:
                raise RuntimeError(
                    "A Naukri dialog is blocking profile updates. Close it "
                    "manually and retry."
                ) from error
        raise RuntimeError(
            "Naukri still has an open dialog. Close it and retry."
        )

    def _open_naukri_editor(
        self,
        aria_label: str,
        field_selector: str,
    ):
        self._dismiss_naukri_modal()
        last_error = None
        for attempt in range(2):
            edit_button = self.page.get_by_role(
                "button",
                name=aria_label,
            )
            try:
                edit_button.first.wait_for(state="visible", timeout=10000)
                visible_buttons = [
                    edit_button.nth(index)
                    for index in range(edit_button.count())
                    if edit_button.nth(index).is_visible()
                ]
                if len(visible_buttons) != 1:
                    raise RuntimeError(
                        f"Expected one visible Naukri '{aria_label}' editor, "
                        f"found {len(visible_buttons)}."
                    )
                visible_buttons[0].click(timeout=10000)
                self._wait_for_naukri_editor_field(
                    field_selector,
                    f"Naukri's '{aria_label}' field was not found.",
                )
                return self.page
            except (PlaywrightError, RuntimeError) as error:
                last_error = error
                self._dismiss_naukri_modal()
                if attempt == 0:
                    self.page.wait_for_timeout(300)
        raise RuntimeError(
            f"Could not open Naukri's '{aria_label}' editor: {last_error}"
        ) from last_error

    def _wait_for_naukri_editor_field(
        self,
        field_selector: str,
        error_message: str,
    ):
        field = self.page.locator(
            f"[role='dialog'] {field_selector}"
        )
        try:
            field.wait_for(state="visible", timeout=10000)
        except PlaywrightError as error:
            self._close_naukri_editor()
            raise RuntimeError(error_message) from error
        if field.count() != 1:
            self._close_naukri_editor()
            raise RuntimeError(error_message)
        return field

    def _save_naukri_editor(self, field_selector: str) -> None:
        save_button = self.page.get_by_role(
            "button",
            name="Save",
            exact=True,
        )
        if save_button.count() != 1:
            raise RuntimeError(
                "Naukri's editor has no unique Save button."
            )
        save_button.click(timeout=10000)
        try:
            self.page.locator(field_selector).wait_for(
                state="hidden",
                timeout=8000,
            )
        except PlaywrightError as error:
            validation_messages = [
                message.strip()
                for message in self.page.locator(
                    "[role='alert'], .error, .error-message, "
                    ".form-error, .validation-error"
                ).all_inner_texts()
                if message.strip()
            ]
            validation_detail = (
                " Validation message: " + "; ".join(validation_messages[:3])
                if validation_messages
                else ""
            )
            raise RuntimeError(
                "Naukri kept the profile editor open after Save. Check "
                "validation messages and the profile manually."
                f"{validation_detail}"
            ) from error

    def _close_naukri_editor(self) -> None:
        close_button = self.page.get_by_role("button", name="Close")
        if close_button.count() and close_button.is_visible():
            close_button.click(timeout=5000)
            self.page.wait_for_timeout(300)
        else:
            self.page.keyboard.press("Escape")
            self.page.wait_for_timeout(300)

    def _update_naukri_headline(self, headline: object) -> bool:
        if not isinstance(headline, str) or not headline.strip():
            return False
        self._open_naukri_editor(
            "Edit resume headline",
            "#FIELD_GPT_TEXTAREA_EDIT",
        )
        field = self._wait_for_naukri_editor_field(
            "#FIELD_GPT_TEXTAREA_EDIT",
            "Naukri's resume headline field was not found.",
        )
        if field.input_value().strip() == headline.strip():
            self._close_naukri_editor()
            return False
        try:
            field.fill(headline.strip())
            self._save_naukri_editor("#FIELD_GPT_TEXTAREA_EDIT")
        except (PlaywrightError, RuntimeError, ValueError):
            self._close_naukri_editor()
            raise
        return True

    def _update_naukri_skills(self, skills: object) -> bool:
        if not isinstance(skills, list):
            raise ValueError("Proposed skills must be a list.")
        values = list(
            dict.fromkeys(
                skill.strip()
                for skill in skills
                if isinstance(skill, str) and skill.strip()
            )
        )
        if not values:
            return False

        self._open_naukri_editor(
            "Edit key skills",
            "#FIELD_PROFILE_KEY_SKILLS",
        )
        field = self._wait_for_naukri_editor_field(
            "#FIELD_PROFILE_KEY_SKILLS",
            "Naukri's key-skills field was not found.",
        )

        existing = {
            self._normalize_naukri_skill(text)
            for text in self.page.locator(".chipsContainer .chip").all_inner_texts()
            if text.strip()
        }
        added_skills = []
        skipped = []
        try:
            for skill in values:
                normalized_skill = self._normalize_naukri_skill(skill)
                if normalized_skill in existing:
                    continue
                self._type_naukri_suggestion_query(field, skill)
                exact_option = self._naukri_exact_suggestion(skill, field)
                if exact_option is None:
                    print(
                        f"SKIPPED: Naukri offered no exact key-skill "
                        f"suggestion for '{skill}'."
                    )
                    skipped.append(skill)
                    continue
                exact_option.click(timeout=10000)
                self.page.wait_for_timeout(200)
                current_skills = {
                    self._normalize_naukri_skill(text)
                    for text in self.page.locator(
                        ".chipsContainer .chip"
                    ).all_inner_texts()
                    if text.strip()
                }
                if normalized_skill not in current_skills:
                    print(
                        f"SKIPPED: Naukri did not stage the exact key "
                        f"skill '{skill}'."
                    )
                    skipped.append(skill)
                    continue
                existing = current_skills
                added_skills.append(skill)
            if added_skills:
                self._save_naukri_editor("#FIELD_PROFILE_KEY_SKILLS")
            else:
                self._close_naukri_editor()
        except (PlaywrightError, RuntimeError, ValueError):
            self._close_naukri_editor()
            raise
        if skipped:
            print(
                "Skipped key skills without an exact Naukri suggestion: "
                + ", ".join(skipped)
            )
        return bool(added_skills)

    def _naukri_exact_suggestion(self, value: str, field=None):
        normalized_value = self._normalize_naukri_skill(value)
        controls_id = (
            field.get_attribute("aria-controls")
            if field is not None
            else None
        )
        if controls_id:
            suggestions = self.page.locator(
                f"#{controls_id} li, #{controls_id} [role='option']"
            )
        else:
            suggestions = self.page.locator(
                "li, [role='option'], .sWrap .chip, .suggestor-box li"
            )
        for suggestion in suggestions.all():
            if (
                suggestion.is_visible()
                and self._normalize_naukri_skill(suggestion.inner_text())
                == normalized_value
            ):
                return suggestion
        return None

    @staticmethod
    def _normalize_naukri_skill(value: str) -> str:
        normalized = re.sub(r"\s+", " ", value).strip()
        normalized = re.sub(
            r"(?:\s*(?:×|✕|Cross))+$",
            "",
            normalized,
            flags=re.IGNORECASE,
        )
        return normalized.casefold()

    def _update_naukri_projects(self, projects: object) -> bool:
        if not isinstance(projects, list):
            raise ValueError("Proposed projects must be a list.")
        entries = [
            item
            for item in projects
            if isinstance(item, dict)
            and isinstance(item.get("title"), str)
            and item["title"].strip()
        ]
        if not entries:
            return False

        self._open_naukri_section("Projects")
        card = self._naukri_section_card("Projects")
        title_selector = (
            "[class*='project-list'] [class*='title'] "
            "> span[class*='truncate']"
        )
        existing = {
            title.strip().casefold()
            for title in card.locator(title_selector).all_inner_texts()
            if title.strip()
        }
        changed = False
        for entry in entries:
            self._dismiss_naukri_modal()
            title = entry["title"].strip()
            if title.casefold() in existing:
                # JobRight-style: the project already exists. Open its editor
                # and update only the description (bullet points) when they
                # differ; otherwise leave the entry untouched.
                if self._reconcile_naukri_project_row(card, title, entry):
                    changed = True
                continue
            add_button = card.locator("[class*='add-link']")
            if add_button.count() != 1:
                raise RuntimeError(
                    "Naukri's Add project control could not be identified."
                )
            add_button.click(timeout=10000)
            self.page.wait_for_timeout(300)
            title_field = self._wait_for_naukri_editor_field(
                "#FIELD_INPUT_PROJECT_TITLE",
                "Naukri's project title field was not found.",
            )
            details_field = self._wait_for_naukri_editor_field(
                "#FIELD_GPT_TEXTAREA_EDIT",
                "Naukri's project description field was not found.",
            )
            try:
                title_field.fill(title)
                description = entry.get("description")
                if isinstance(description, str) and description.strip():
                    details_field.fill(description.strip())
                self._save_naukri_editor("#FIELD_INPUT_PROJECT_TITLE")
            except (PlaywrightError, RuntimeError, ValueError):
                self._close_naukri_editor()
                raise
            existing.add(title.casefold())
            changed = True
        return changed

    def _reconcile_naukri_project_row(
        self,
        card,
        title: str,
        entry: dict,
    ) -> bool:
        """Update an existing project's description bullets only.

        Mirrors the JobRight workflow: when a project already exists on the
        profile, open its editor and update the description (bullet points)
        only when they differ from the resume. If the bullets already match,
        the entry is left untouched.
        """
        self._dismiss_naukri_modal()
        project_titles = card.locator(
            "[class*='project-list'] [class*='title'] "
            "> span[class*='truncate']"
        )
        target_row = None
        for index in range(project_titles.count()):
            title_locator = project_titles.nth(index)
            if title_locator.inner_text().strip().casefold() == title.casefold():
                target_row = title_locator.locator(
                    "xpath=ancestor::div[contains(@class, 'title')][1]"
                )
                break
        if target_row is None:
            raise RuntimeError(
                f"Could not find Naukri's existing project '{title}' to "
                "reconcile."
            )

        edit_button = target_row.locator(
            "[role='button'][class*='edit-icon']"
        )
        if edit_button.count() != 1:
            raise RuntimeError(
                "Naukri's project edit control could not be identified."
            )
        edit_button.first.click(timeout=10000)
        self.page.wait_for_timeout(300)

        title_field = self._wait_for_naukri_editor_field(
            "#FIELD_INPUT_PROJECT_TITLE",
            "Naukri's project title field was not found.",
        )
        details_field = self._wait_for_naukri_editor_field(
            "#FIELD_GPT_TEXTAREA_EDIT",
            "Naukri's project description field was not found.",
        )

        proposed_description = entry.get("description")
        if not isinstance(proposed_description, str):
            proposed_description = ""
        existing_description = details_field.input_value().strip()

        if proposed_description and existing_description != proposed_description:
            try:
                details_field.fill(proposed_description.strip())
                self._save_naukri_editor("#FIELD_INPUT_PROJECT_TITLE")
            except (PlaywrightError, RuntimeError, ValueError):
                self._close_naukri_editor()
                raise
            return True

        self._close_naukri_editor()
        return False

    def submit_application(self, job: dict) -> dict:
        """Submit a one-step Naukri application after explicit user approval."""
        if self.page is None:
            raise RuntimeError("Browser is not started.")

        job_url = job.get("job_url")
        if not job_url:
            raise ValueError("A job URL is required to submit an application.")
        parsed_url = urlparse(job_url)
        if (
            parsed_url.scheme != "https"
            or not self._is_naukri_host(parsed_url.hostname)
        ):
            raise ValueError("Refusing to apply outside naukri.com.")

        self.page.goto(
            job_url,
            wait_until="domcontentloaded",
            timeout=60000,
        )
        self.page.wait_for_timeout(3000)

        if not self._is_naukri_host(urlparse(self.page.url).hostname):
            return {
                "status": "MANUAL_ACTION_REQUIRED",
                "message": (
                    "The job opened outside Naukri. No application action "
                    "was attempted."
                ),
            }

        if self.detect_security_challenge():
            return {
                "status": "SECURITY_CHALLENGE",
                "message": (
                    "Naukri requires a security check. Complete it manually; "
                    "no application action was attempted."
                ),
            }

        current_url = self.page.url.lower()
        page_text = self.page.locator("body").inner_text()
        lowered_text = page_text.lower()
        if "login" in current_url or "login to naukri" in lowered_text:
            return {
                "status": "LOGIN_REQUIRED",
                "message": (
                    "The saved Naukri session is not signed in. Sign in "
                    "manually, then review this job again."
                ),
            }

        expected_title = str(job.get("title") or "").strip()
        if not expected_title or expected_title.casefold() not in lowered_text:
            return {
                "status": "MANUAL_ACTION_REQUIRED",
                "message": (
                    "The opened page does not clearly match the approved "
                    "job title. No application action was attempted."
                ),
            }

        if re.search(
            r"\b(?:you have already applied|application submitted "
            r"successfully|you have successfully applied)\b",
            lowered_text,
        ):
            return {
                "status": "ALREADY_APPLIED",
                "message": (
                    "Naukri indicates that this job was already applied to."
                ),
            }

        applied_controls = []
        for role in ("button", "link"):
            locator = self.page.get_by_role(
                role,
                name=re.compile(r"^applied$", re.IGNORECASE),
            )
            for index in range(locator.count()):
                control = locator.nth(index)
                if control.is_visible():
                    applied_controls.append(control)
        if applied_controls:
            return {
                "status": "ALREADY_APPLIED",
                "message": (
                    "Naukri indicates that this job was already applied to."
                ),
            }

        apply_pattern = re.compile(r"^apply(?: now)?$", re.IGNORECASE)
        actions = []
        for role in ("button", "link"):
            locator = self.page.get_by_role(role, name=apply_pattern)
            for index in range(locator.count()):
                action = locator.nth(index)
                if action.is_visible() and action.is_enabled():
                    actions.append(action)

        if len(actions) != 1:
            return {
                "status": "MANUAL_ACTION_REQUIRED",
                "message": (
                    "Could not identify exactly one supported Apply action. "
                    "Open the job and apply manually."
                ),
            }

        try:
            actions[0].click(timeout=10000)
            self.page.wait_for_timeout(3000)
            if self.detect_security_challenge():
                return {
                    "status": "UNCONFIRMED",
                    "message": (
                        "A security check appeared after the Apply action. "
                        "Check your Naukri profile before retrying."
                    ),
                }

            current_host = urlparse(self.page.url).hostname
            if not self._is_naukri_host(current_host):
                return {
                    "status": "UNCONFIRMED",
                    "message": (
                        "The Apply action opened an external application "
                        "site. No further interaction was attempted; check "
                        "the site manually."
                    ),
                }

            confirmation_text = (
                self.page.locator("body").inner_text().lower()
            )
            confirmation_phrases = (
                "application submitted successfully",
                "you have successfully applied",
                "your application has been submitted",
                "you have already applied",
            )
            applied_control = self.page.get_by_role(
                "button",
                name=re.compile(r"^applied$", re.IGNORECASE),
            )
            if (
                any(
                    phrase in confirmation_text
                    for phrase in confirmation_phrases
                )
                or applied_control.count() > 0
            ):
                return {
                    "status": "APPLIED",
                    "message": "Naukri confirmed the application.",
                }
        except PlaywrightError:
            return {
                "status": "UNCONFIRMED",
                "message": (
                    "The Apply action did not complete cleanly. Check your "
                    "Naukri profile before retrying."
                ),
            }

        return {
            "status": "UNCONFIRMED",
            "message": (
                "Naukri did not clearly confirm submission. Check your "
                "profile manually; this job will not be retried automatically."
            ),
        }

    @staticmethod
    def _is_naukri_host(hostname: str | None) -> bool:
        return bool(
            hostname
            and (
                hostname.lower() == "naukri.com"
                or hostname.lower().endswith(".naukri.com")
            )
        )

    def search_jobs(
        self,
        role: str,
        location: str = "",
        posted_within_hours: int | None = None,
        experience: dict[str, int] | None = None,
    ):
        """
        Search Naukri for a role and location.
        """

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        role_query = quote_plus(role)

        if location:
            location_query = quote_plus(location)

            url = (
                "https://www.naukri.com/"
                f"{role_query}-jobs-in-{location_query}"
            )

        else:
            url = (
                "https://www.naukri.com/"
                f"{role_query}-jobs"
            )

        query_params = {}
        if experience is not None:
            minimum = int(experience.get("minimum", 0))
            maximum = int(experience.get("maximum", 2))
            if minimum < 0 or maximum < minimum:
                raise ValueError(
                    "experience must contain a non-negative minimum "
                    "no greater than its maximum."
                )
            query_params["experience"] = minimum

        if posted_within_hours is not None:
            if posted_within_hours <= 0:
                raise ValueError("posted_within_hours must be positive.")
            if posted_within_hours <= 24:
                query_params["jobAge"] = 1

        if query_params:
            url += "?" + urlencode(query_params)

        print("\nOpening search URL:")
        print(url)

        self.page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=60000
        )

        # Allow dynamically loaded job results to render.
        self.page.wait_for_timeout(5000)

        print("\nCurrent URL:")
        print(self.page.url)

        print("\nPage title:")
        print(self.page.title())

        return self.page

    def get_page_title(self) -> str:
        """Return the current browser page title."""

        if self.page is None:
            return ""

        return self.page.title()

    def get_current_url(self) -> str:
        """Return the current browser URL."""

        if self.page is None:
            return ""

        return self.page.url

    def get_visible_text(self) -> str:
        """Return visible text from the current page."""

        if self.page is None:
            return ""

        return self.page.locator("body").inner_text()

    def detect_security_challenge(self) -> bool:
        """
        Detect common CAPTCHA/security verification pages.
        """

        if self.page is None:
            return False

        page_text = self.page.locator("body").inner_text().lower()

        security_keywords = [
            "captcha",
            "recaptcha",
            "hcaptcha",
            "verify you are human",
            "verification required",
            "security check",
            "enter otp",
            "one time password"
        ]

        for keyword in security_keywords:
            if keyword in page_text:
                return True

        return False

    def detect_access_denied(self) -> bool:
        """Return whether the current page is Naukri's access-denied page."""
        if self.page is None:
            return False

        return self.page.title().strip().lower().startswith("access denied")

    def get_job_cards(self) -> list:
        """
        Extract visible job cards from the current search page.
        """

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        # Wait for the page to render.
        self.page.wait_for_timeout(7000)

        # Detect security challenges first.
        if self.detect_security_challenge():
            print(
                "Security challenge detected. "
                "Manual action is required."
            )
            return []

        selectors = [
            "div.srp-jobtuple-wrapper",
            "article.jobTuple",
            "div.jobTuple",
            "article"
        ]

        job_cards = []

        for selector in selectors:

            try:

                cards = self.page.locator(selector)

                count = cards.count()

                if count > 0:

                    print(
                        f"Found {count} elements using selector: "
                        f"{selector}"
                    )
                    print(f"\nDEBUG: Processing {count} cards using selector: {selector}")

                    for index in range(count):

                        try:

                            card = cards.nth(index)

                            # ------------------------------------------------
                            # TEMPORARY DEBUG
                            # Print complete text of each job card.
                            # This will help us identify the current
                            # Naukri "posted" field.
                            # ------------------------------------------------



                            title_locator = card.locator("a.title")
                            company_locator = card.locator("a.comp-name")
                            location_locator = card.locator("span.locWdth")
                            experience_locator = card.locator("span.expwdth")
                            posted_locator = card.locator("span.job-post-day")

                            # ------------------------------------------------
                            # Job fields
                            # ------------------------------------------------

                            title = ""
                            company = ""
                            location = ""
                            experience = ""
                            posted = ""
                            job_url = ""

                            # ------------------------------------------------
                            # Title
                            # ------------------------------------------------

                            title_locator = card.locator(
                                "a.title"
                            )

                            if title_locator.count() > 0:

                                title = (
                                    title_locator.first.inner_text()
                                )

                                href = (
                                    title_locator.first.get_attribute(
                                        "href"
                                    )
                                )

                                if href:
                                    job_url = href

                            # ------------------------------------------------
                            # Company
                            # ------------------------------------------------

                            # ------------------------------------------------
# Company
# ------------------------------------------------

                            company_locator = card.locator("a.comp-name")

                            if company_locator.count() > 0:
                                company = company_locator.first.inner_text().strip()

                                if "synapse" in company.lower():
                                    print("\n========== SYNAPSE CARD HTML ==========")
                                    print(card.evaluate("(element) => element.outerHTML"))
                                    print("========== END SYNAPSE CARD HTML ==========\n")

                            # ------------------------------------------------
                            # Location
                            # ------------------------------------------------
                            location_locator = card.locator("span.locWdth")

                            if location_locator.count() > 0:
                                location = location_locator.first.inner_text().strip()

                            if not location:
                                location_locator = card.locator("span.locWdth2")

                                if location_locator.count() > 0:
                                    location = location_locator.first.inner_text().strip()

                            if not location:
                                location = card.get_attribute("data-location") or ""
                            # ------------------------------------------------
                            # Experience
                            # ------------------------------------------------

                            experience_locator = card.locator("span.expwdth")

                            if experience_locator.count() > 0:
                                experience = experience_locator.first.inner_text().strip()

                            if not experience:
                                experience = card.get_attribute("data-experience") or ""

                            # ------------------------------------------------
                            # Posted time/date
                            # ------------------------------------------------

                            posted_locator = card.locator(
                                "span.job-post-day"
                            )

                            if posted_locator.count() > 0:

                                posted = (
                                    posted_locator.first.inner_text()
                                )

                            # ------------------------------------------------
                            # Save job
                            # ------------------------------------------------

                            if title or job_url:

                                job_cards.append(
                                    {
                                        "title": title.strip(),
                                        "company": company.strip(),
                                        "location": location.strip(),
                                        "experience": experience.strip(),
                                        "posted": posted.strip(),
                                        "job_url": job_url,
                                        "source": "Naukri"
                                    }
                                )

                        except Exception as error:

                            print(
                            f"\n========== CARD EXTRACTION ERROR =========="
                            )
                            print(f"Card index: {index}")
                            print(f"Error type: {type(error).__name__}")
                            print(f"Error: {error}")
                            print("============================================")

                    if job_cards:
                        break

            except Exception as error:

                print(
                    f"Selector failed: {selector}"
                )

                print(error)

        return job_cards

    def get_job_description(self, job_url: str) -> str:
        """
        Open an individual Naukri job page and extract
        the visible job description.
        """

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        if not job_url:
            return ""

        print("\nOpening job URL:")
        print(job_url)

        try:

            self.page.goto(
                job_url,
                wait_until="domcontentloaded",
                timeout=60000
            )

            self.page.wait_for_timeout(4000)

            print("\nJob page URL:")
            print(self.page.url)

            print("\nJob page title:")
            print(self.page.title())

            # Security check
            if self.detect_security_challenge():

                print(
                    "\nSecurity challenge detected."
                )

                print(
                    "Manual action is required."
                )

                return ""

            # Get all visible page text.
            body = self.page.locator("body")

            if body.count() == 0:
                return ""

            page_text = body.inner_text()

            print(
                "\nPage text length:",
                len(page_text)
            )

            # Print a limited preview for diagnosis.
            print(
                "\n========== JOB PAGE PREVIEW =========="
            )

            print(page_text[:5000])

            # Current/common Naukri description selectors.
            selectors = [
                "div.dang-inner-html",
                "div.styles_job-desc-container__tx3BB",
                "div.job-desc",
                "section.job-desc",
                "[class*='job-desc']",
                "[class*='jobDescription']"
            ]

            for selector in selectors:

                try:

                    locator = self.page.locator(
                        selector
                    )

                    count = locator.count()

                    if count > 0:

                        print(
                            f"\nFound description selector: "
                            f"{selector}"
                        )

                        text = locator.first.inner_text()

                        if text.strip():

                            return text.strip()

                except Exception as error:

                    print(
                        f"Selector failed: {selector}"
                    )

                    print(error)

            print(
                "\nNo known description selector matched."
            )

            return ""

        except Exception as error:

            print(
                "\nCould not open/extract job description."
            )

            print(
                type(error).__name__,
                error
            )

            return ""

    def debug_job_page(self) -> dict:
        """
        Collect basic information about the current job page
        to help identify the current Naukri DOM structure.
        """

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        result = {
            "url": self.page.url,
            "title": self.page.title(),
            "body_text_length": 0,
            "body_text_preview": "",
            "div_count": 0,
            "section_count": 0
        }

        try:

            body_text = self.page.locator(
                "body"
            ).inner_text()

            result["body_text_length"] = len(body_text)

            result["body_text_preview"] = body_text[:5000]

            result["div_count"] = self.page.locator(
                "div"
            ).count()

            result["section_count"] = self.page.locator(
                "section"
            ).count()

        except Exception as error:

            result["error"] = str(error)

        return result

    def extract_job_details(
        self,
        job: dict
    ) -> dict:
        """
        Open an individual Naukri job page and extract
        the complete job details.
        """

        if self.page is None:
            raise RuntimeError(
                "Browser is not started. Call start() first."
            )

        job_url = job.get("job_url", "")

        if not job_url:
            return job

        print("\nOpening job:")
        print(job_url)

        try:

            self.page.goto(
                job_url,
                wait_until="domcontentloaded",
                timeout=60000
            )

            self.page.wait_for_timeout(4000)

            # Check for CAPTCHA / OTP / security challenge
            if self.detect_security_challenge():

                print(
                    "Security challenge detected."
                )

                print(
                    "Manual action is required."
                )

                job["security_challenge"] = True

                return job

            job["security_challenge"] = False

            # -----------------------------------------
            # Job description
            # -----------------------------------------

            description = ""

            description_selectors = [
                "div.dang-inner-html",
                "div.styles_job-desc-container__tx3BB",
                "div.job-desc",
                "section.job-desc",
                "[class*='jobDescription']",
                "[class*='job-desc']",
            ]
            description_issues = []

            for selector in description_selectors:

                locator = self.page.locator(
                    selector
                )

                if locator.count() == 0:
                    continue

                text = locator.first.inner_text().strip()

                if not text:
                    continue

                issues = self._description_quality_issues(text)
                if not description or (description_issues and not issues):
                    description = text
                    description_issues = issues

                if not issues:
                    break

            job["job_description"] = description
            job["description_quality_issues"] = description_issues

            # -----------------------------------------
            # Employment type
            # -----------------------------------------

            page_text = self.page.locator(
                "body"
            ).inner_text()

            employment_type = ""

            for line in page_text.splitlines():

                line = line.strip()

                if line.startswith(
                    "Employment Type:"
                ):

                    employment_type = (
                        line.replace(
                            "Employment Type:",
                            ""
                        ).strip()
                    )

                    break

            job["employment_type"] = employment_type

            # -----------------------------------------
            # Education
            # -----------------------------------------

            education = []

            education_keywords = [
                "UG:",
                "PG:"
            ]

            lines = page_text.splitlines()

            for line in lines:

                line = line.strip()

                for keyword in education_keywords:

                    if line.startswith(keyword):

                        value = (
                            line.replace(
                                keyword,
                                ""
                            ).strip()
                        )

                        if value:
                            education.append(value)

            job["education"] = education

            # -----------------------------------------
            # Update experience if available
            # -----------------------------------------

            if not job.get("experience"):

                import re

                experience_pattern = (
                    r"\b(\d+)\s*[-–]\s*(\d+)\s*(?:years?|yrs?)\b"
                    r"|\b(\d+)\s*\+\s*(?:years?|yrs?)\b"
                )

                experience_match = re.search(
                    experience_pattern,
                    page_text,
                    re.IGNORECASE
                )

                if experience_match:

                    if experience_match.group(1) and experience_match.group(2):
                        job["experience"] = (
                            f"{experience_match.group(1)}-"
                            f"{experience_match.group(2)} years"
                        )

                    elif experience_match.group(3):
                        job["experience"] = (
                            f"{experience_match.group(3)}+ years"
                        )

            # -----------------------------------------
            # Return normalized job
            # -----------------------------------------

            return job

        except Exception as error:

            print(
                "\nCould not extract job details."
            )

            print(
                type(error).__name__,
                error
            )

            job["extraction_error"] = str(error)

            return job

    @classmethod
    def _description_quality_issues(cls, description: str) -> list[str]:
        lowered_description = description.lower()
        return [
            f"Page interface text detected: {marker}"
            for marker in cls.DESCRIPTION_CONTAMINATION_MARKERS
            if marker in lowered_description
        ]

    def close(self):
        """Close browser and Playwright."""

        if self.browser:

            self.browser.close()

            self.browser = None

        if self.playwright:

            self.playwright.stop()

            self.playwright = None

        self.page = None
