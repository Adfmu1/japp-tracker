import re
from pathlib import Path

from app import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_all_forms_disable_browser_autocomplete():
    templates = (ROOT / "app/templates").glob("*.html")

    for template_path in templates:
        template = template_path.read_text()
        for form_tag in re.findall(r"<form\b[^>]*>", template):
            assert re.search(r'\bautocomplete=["\']off["\']', form_tag), (
                f"{template_path.name} form lacks autocomplete=off: {form_tag}"
            )

        explicit_autocomplete_values = re.findall(
            r'\bautocomplete=["\']([^"\']+)["\']',
            template,
        )
        assert all(value == "off" for value in explicit_autocomplete_values), (
            f"{template_path.name} has an explicit autocomplete value other than off"
        )


def test_base_template_loads_built_stylesheet():
    app = create_app()

    with app.test_request_context("/"):
        html = app.jinja_env.get_template("base.html").render(
            current_user=type("AnonymousUser", (), {"is_authenticated": False})(),
            get_flashed_messages=lambda **_: [],
        )

    assert "/static/css/app.css" in html


def test_base_template_has_accessible_navigation_and_skip_link():
    template = (ROOT / "app/templates/base.html").read_text()

    assert 'href="#main-content"' in template
    assert 'id="main-content"' in template
    assert '<nav class="page-shell site-nav' in template
    assert 'aria-label="Main navigation"' in template


def test_base_template_shows_about_link_and_has_no_footer():
    app = create_app()

    with app.test_request_context("/"):
        html = app.jinja_env.get_template("base.html").render(
            current_user=type("AnonymousUser", (), {"is_authenticated": False})(),
            get_flashed_messages=lambda **_: [],
        )

    assert html.index('href="/about"') < html.index('href="/login"')
    assert "<footer" not in html


def test_shared_buttons_have_consistent_default_and_hover_shadows():
    source_css = (ROOT / "app/static/css/input.css").read_text()
    built_css = (ROOT / "app/static/css/app.css").read_text()

    assert "box-shadow: 0 2px 6px rgb(25 53 45 / 15%)" in source_css
    assert "box-shadow: 0 3px 8px rgb(25 53 45 / 22%)" in source_css
    assert "box-shadow 140ms ease" in source_css
    assert ".button{cursor:pointer" in built_css
    assert "box-shadow:0 2px 6px #19352d26" in built_css
    assert (
        ".button:hover{transform:translateY(-1px);box-shadow:0 3px 8px #19352d38}"
        in built_css
    )


def test_about_page_centers_description_and_shows_secure_github_link():
    response = create_app().test_client().get("/about")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "About Japp" in html
    assert "text-center" in html
    assert (
        "Japp helps you keep track of your job applications, organize opportunity "
        "details, and follow each application’s progress in one place."
    ) in " ".join(html.split())
    assert 'href="https://github.com/adfmu1"' in html
    assert re.search(r'target="_blank"\s+rel="noopener noreferrer"', html)
    assert re.search(
        r'<a\b[^>]*class="[^"]*\bunderline\b[^"]*\bdecoration-fuchsia-700\b[^"]*"[^>]*>'
        r"GitHub profile</a>",
        html,
    )


def test_base_template_uses_logo_as_favicon_and_left_aligned_brand():
    template = (ROOT / "app/templates/base.html").read_text()
    css = (ROOT / "app/static/css/input.css").read_text()

    assert 'rel="icon"' in template
    assert "filename='logo.png'" in template
    assert 'class="page-shell flex flex-wrap items-center justify-start' in template
    assert 'class="brand-link flex items-center gap-3"' in template
    assert 'alt=""' in template
    assert 'width="50" height="50"' in template
    assert "font-size: 2.5rem" in css
    assert "width: 3.125rem" in css


def test_tailwind_build_contains_responsive_utility_classes():
    css = (ROOT / "app/static/css/app.css").read_text()

    assert ".flex" in css
    assert ".grid" in css
    assert ".sticky" in css
    assert ".grid-cols-3" in css
    assert "auto-fit" in css
    assert "min(100%,20rem)" in css


def test_tailwind_source_has_accessible_focus_and_reduced_motion_styles():
    css = (ROOT / "app/static/css/input.css").read_text()

    assert ":focus-visible" in css
    assert "prefers-reduced-motion: reduce" in css
    assert "outline: 3px solid" in css


def test_application_template_uses_sticky_filters_and_responsive_cards():
    template = (ROOT / "app/templates/applications.html").read_text()
    card = (ROOT / "app/templates/_job-application.html").read_text()

    assert 'class="filter-panel"' in template
    assert 'class="application-grid"' in template
    assert "<article" in card
    assert "application-card" in card


def test_filter_panel_does_not_stick_on_small_screens():
    source_css = (ROOT / "app/static/css/input.css").read_text()
    built_css = (ROOT / "app/static/css/app.css").read_text()

    assert re.search(r"\.filter-panel\s*\{\s*position:\s*static;", source_css)
    assert re.search(
        r"@media \(min-width: 640px\)[\s\S]*?\.filter-panel\s*\{[^}]*"
        r"position:\s*sticky;",
        source_css,
    )
    assert re.search(r"\.filter-panel\{[^}]*position:static", built_css)
    assert re.search(
        r"@media \(min-width:640px\)[\s\S]*?\.filter-panel\{[^}]*position:sticky",
        built_css,
    )


def test_application_details_and_delete_sections_use_responsive_columns():
    template = (ROOT / "app/templates/application_detail.html").read_text()
    css = (ROOT / "app/static/css/input.css").read_text()

    assert 'class="application-edit-layout application-edit-layout-edit"' in template
    assert ".application-edit-layout" in css
    assert "grid-template-columns: minmax(0, 2fr) minmax(16rem, 1fr)" in css


def test_account_delete_is_revealed_using_native_disclosure():
    template = (ROOT / "app/templates/account.html").read_text()

    assert "<details" in template
    assert "<summary" in template
    assert "onclick=" not in template
