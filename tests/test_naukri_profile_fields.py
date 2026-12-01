from src.ingestion.naukri_browser import NaukriBrowser


class FakeSuggestion:
    def __init__(self, text):
        self.text = text

    def is_visible(self):
        return True

    def inner_text(self):
        return self.text


class FakeSuggestions:
    def __init__(self, suggestions):
        self.suggestions = suggestions

    def all(self):
        return self.suggestions


class FakePage:
    def __init__(self, suggestions):
        self.suggestions = suggestions

    def locator(self, selector):
        assert selector == "li, [role='option'], .sWrap .chip, .suggestor-box li"
        return FakeSuggestions(self.suggestions)

    def wait_for_timeout(self, timeout):
        pass


class FakeTypingField:
    def __init__(self, maxlength):
        self.maxlength = maxlength
        self.calls = []

    def get_attribute(self, name):
        assert name == "maxlength"
        return self.maxlength

    def fill(self, value):
        self.calls.append(("fill", value))

    def press_sequentially(self, value, delay):
        self.calls.append(("type", value, delay))


class FakeTextLocator:
    def __init__(self, text):
        self.text = text

    def count(self):
        return 1

    def inner_text(self):
        return self.text


class FakeEmploymentRow:
    def __init__(self, title, company, dates):
        self.fields = {
            "[class*='emp-desg']": FakeTextLocator(title),
            "[class*='emp-org']": FakeTextLocator(company),
            "[class*='experienceType']": FakeTextLocator(dates),
        }

    def locator(self, selector):
        return self.fields[selector]


class FakeEditorButton:
    def __init__(self, visible):
        self.visible = visible
        self.clicked = False

    def is_visible(self):
        return self.visible

    def wait_for(self, state, timeout):
        assert state == "visible"

    def click(self, timeout):
        self.clicked = True


class FakeEditorButtons:
    def __init__(self, buttons):
        self.buttons = buttons
        self.first = buttons[0]

    def count(self):
        return len(self.buttons)

    def nth(self, index):
        return self.buttons[index]


class FakeEditorPage:
    def __init__(self, buttons):
        self.buttons = FakeEditorButtons(buttons)
        self.field = FakeHeadlineField("")
        self.locator_selectors = []

    def get_by_role(self, role, name=None):
        if role == "dialog":
            return FakeDialogs([])
        assert role == "button"
        assert name == "Edit key skills"
        return self.buttons

    def locator(self, selector):
        self.locator_selectors.append(selector)
        return self.field

    def wait_for_timeout(self, timeout):
        pass


class FakeScopedSuggestionPage:
    def __init__(self, suggestions):
        self.suggestions = suggestions

    def locator(self, selector):
        assert selector == "#skill-suggestions li, #skill-suggestions [role='option']"
        return FakeSuggestions(self.suggestions)


class FakeSuggestionField:
    def get_attribute(self, name):
        assert name == "aria-controls"
        return "skill-suggestions"


class FakeHeadlineField:
    def __init__(self, value):
        self.value = value
        self.filled = None

    def count(self):
        return 1

    def wait_for(self, state, timeout):
        assert state == "visible"

    def input_value(self):
        return self.value

    def fill(self, value):
        self.filled = value


class FakeHeadlinePage:
    def __init__(self, field):
        self.field = field
        self.selectors = []

    def locator(self, selector):
        self.selectors.append(selector)
        return self.field


class FakeSectionHeading:
    first = None

    def __init__(self, card):
        self.first = self
        self.card = card
        self.xpath = None

    def filter(self, has_text):
        assert has_text == "Projects"
        return self

    def count(self):
        return 1

    def wait_for(self, state, timeout):
        assert state == "visible"

    def locator(self, selector):
        self.xpath = selector
        return self.card


class FakeSectionPage:
    def __init__(self, heading):
        self.heading = heading
        self.selector = None

    def locator(self, selector):
        self.selector = selector
        return self.heading


class FakeSectionCard:
    def wait_for(self, state, timeout):
        assert state == "visible"


class FakeDialog:
    def __init__(self):
        self.visible = True

    def is_visible(self):
        return self.visible

    def wait_for(self, state, timeout):
        assert state in {"visible", "hidden"}
        self.visible = state == "visible"


class FakeDialogs:
    def __init__(self, dialogs):
        self.dialogs = dialogs

    def count(self):
        return len(self.dialogs)

    def nth(self, index):
        return self.dialogs[index]


class FakeKeyboard:
    def __init__(self):
        self.pressed = []

    def press(self, key):
        self.pressed.append(key)


class FakeDismissPage:
    def __init__(self, dialogs):
        self.dialogs = FakeDialogs(dialogs)
        self.keyboard = FakeKeyboard()

    def get_by_role(self, role):
        assert role == "dialog"
        return self.dialogs


def test_naukri_skill_normalization_ignores_chip_remove_icon_and_spacing():
    assert NaukriBrowser._normalize_naukri_skill("  Data   Engineering × ") == (
        "data engineering"
    )


def test_naukri_skill_normalization_ignores_live_chip_remove_label():
    assert NaukriBrowser._normalize_naukri_skill("PythonCross") == "python"


def test_naukri_exact_suggestion_matches_skill_chip_with_remove_icon():
    browser = NaukriBrowser()
    suggestion = FakeSuggestion("Data Engineering\n×")
    browser.page = FakePage([suggestion])

    assert browser._naukri_exact_suggestion("Data Engineering") is suggestion


def test_naukri_exact_suggestion_is_scoped_to_the_active_input():
    browser = NaukriBrowser()
    suggestion = FakeSuggestion("Python")
    browser.page = FakeScopedSuggestionPage([suggestion])

    assert browser._naukri_exact_suggestion(
        "Python",
        FakeSuggestionField(),
    ) is suggestion


def test_naukri_editor_uses_the_single_visible_control():
    hidden = FakeEditorButton(False)
    visible = FakeEditorButton(True)
    browser = NaukriBrowser()
    page = FakeEditorPage([hidden, visible])
    browser.page = page

    browser._open_naukri_editor(
        "Edit key skills",
        "#FIELD_PROFILE_KEY_SKILLS",
    )

    assert not hidden.clicked
    assert visible.clicked
    assert page.locator_selectors == [
        "[role='dialog'] #FIELD_PROFILE_KEY_SKILLS"
    ]


def test_naukri_dismisses_open_modal_before_updating_another_section():
    dialog = FakeDialog()
    page = FakeDismissPage([dialog])
    browser = NaukriBrowser()
    browser.page = page

    browser._dismiss_naukri_modal()

    assert page.keyboard.pressed == ["Escape"]
    assert not dialog.visible


def test_naukri_headline_uses_current_profile_textarea():
    field = FakeHeadlineField("Old headline")
    page = FakeHeadlinePage(field)
    browser = NaukriBrowser()
    browser.page = page
    browser._open_naukri_editor = lambda label, selector: None
    saved_selectors = []
    browser._save_naukri_editor = saved_selectors.append

    assert browser._update_naukri_headline("New headline")

    assert page.selectors == [
        "[role='dialog'] #FIELD_GPT_TEXTAREA_EDIT"
    ]
    assert field.filled == "New headline"
    assert saved_selectors == ["#FIELD_GPT_TEXTAREA_EDIT"]


def test_naukri_section_card_uses_current_widget_markup():
    card = FakeSectionCard()
    heading = FakeSectionHeading(card)
    page = FakeSectionPage(heading)
    browser = NaukriBrowser()
    browser.page = page

    assert browser._naukri_section_card("Projects") is card

    assert page.selector == (
        "[class*='widgetHead'] [class*='widgetTitle']"
    )
    assert heading.xpath == (
        "xpath=ancestor::div[contains(@class, 'card')][1]"
    )


def test_naukri_skill_search_types_a_prefix_to_open_suggestions():
    browser = NaukriBrowser()
    browser.page = FakePage([])
    field = FakeTypingField("5")

    browser._type_naukri_suggestion_query(field, "Python")

    assert field.calls == [("fill", ""), ("type", "Pytho", 35)]


def test_naukri_skill_search_limits_long_input_to_five_characters():
    browser = NaukriBrowser()
    browser.page = FakePage([])
    field = FakeTypingField("100")

    browser._type_naukri_suggestion_query(field, "Data Engineering")

    assert field.calls == [("fill", ""), ("type", "Data", 35)]


def test_naukri_date_parts_extracts_only_resume_supported_parts():
    assert NaukriBrowser._naukri_date_parts("Feb 2020") == ("2020", "Feb")
    assert NaukriBrowser._naukri_date_parts("2020") == ("2020", None)
    assert NaukriBrowser._naukri_date_parts(None) == (None, None)


def test_naukri_employment_matching_avoids_existing_resume_record_duplicates():
    row = FakeEmploymentRow(
        "Associate Data Crawling",
        "Rubick.AI",
        "Full-time\nAug 2026 to Present",
    )

    assert NaukriBrowser._naukri_employment_matches(
        "Associate Data Crawling (AI Data Pipelines)",
        "Rubick.AI",
        "Aug 2026",
        row,
    )


def test_naukri_employment_matching_requires_the_same_company_and_start_date():
    row = FakeEmploymentRow(
        "Associate Data Crawling",
        "Rubick.AI",
        "Full-time\nAug 2026 to Present",
    )

    assert not NaukriBrowser._naukri_employment_matches(
        "Associate Data Crawling",
        "Different Company",
        "Aug 2026",
        row,
    )
    assert not NaukriBrowser._naukri_employment_matches(
        "Associate Data Crawling",
        "Rubick.AI",
        "Jan 2024",
        row,
    )


def test_naukri_profile_update_respects_selected_sections(monkeypatch):
    class FakePage:
        url = "https://www.naukri.com/mnjuser/profile"

        def get_by_role(self, role):
            assert role == "dialog"
            return FakeDialogs([])

        def goto(self, *args, **kwargs):
            pass

        def wait_for_timeout(self, timeout):
            pass

    browser = NaukriBrowser()
    browser.page = FakePage()
    browser.detect_security_challenge = lambda: False
    called = []

    def updater(name):
        def update(value):
            called.append(name)
            return True

        return update

    browser._update_naukri_headline = updater("headline")
    browser._update_naukri_skills = updater("skills")
    browser._update_naukri_employment = updater("employment")
    browser._update_naukri_projects = updater("projects")

    changed = browser.update_profile_fields(
        {
            "sections": ["skills", "employment"],
            "data": {
                "headline": "Analyst",
                "skills": ["Python"],
                "employment": [],
                "projects": [{"title": "Project"}],
            },
        }
    )

    assert called == ["skills", "employment"]
    assert changed == ["skills", "employment"]
