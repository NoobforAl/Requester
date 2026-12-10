"""Every admin page renders with the Unfold theme, its filters and columns."""

import pytest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import User
from django.urls import reverse

from applications.models import Application
from candidates.models import JobSearch
from conftest import make_pdf
from employers.models import JobPosting, Skill

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff_client(client):
    client.force_login(User.objects.create_superuser("root", "root@example.com", "pw"))
    return client


@pytest.fixture
def some_data(make_employer, make_candidate, make_posting):
    posting = make_posting(make_employer("acme"), deadline="2000-01-01")
    posting.skills.add(Skill.objects.create(name="Go"))
    candidate = make_candidate("sara", is_open_to_work=False)
    application = Application.objects.create(
        candidate=candidate, posting=posting, resume=make_pdf()
    )
    application.change_status(Application.Status.ACCEPTED)
    JobSearch.objects.create(query="go", results=0)
    return application


def admin_url(model, view: str, *args) -> str:
    meta = model._meta
    return reverse(f"admin:{meta.app_label}_{meta.model_name}_{view}", args=args)


def test_every_changelist_renders(staff_client, some_data):
    for model in admin.site._registry:
        response = staff_client.get(admin_url(model, "changelist"))
        assert response.status_code == 200, model


def test_filters_and_change_pages_render(staff_client, some_data):
    posting = some_data.posting
    pages = [
        admin_url(Application, "changelist") + "?status=accepted",
        admin_url(type(posting), "changelist")
        + "?created_at_from_0=2000-01-01&created_at_from_1=00:00:00&salary_max_from=0",
        admin_url(Application, "change", some_data.pk),
        admin_url(type(posting), "change", posting.pk),
        admin_url(type(posting), "add"),
        admin_url(User, "change", some_data.candidate.user.pk),
        reverse("admin:index"),
    ]
    for url in pages:
        response = staff_client.get(url)
        assert response.status_code == 200, url


def test_labels_show_status_and_state(staff_client, some_data):
    jobs = staff_client.get(admin_url(type(some_data.posting), "changelist"))
    assert "Past deadline" in jobs.content.decode()
    applications = staff_client.get(admin_url(Application, "changelist"))
    assert some_data.get_status_display() in applications.content.decode()


def test_job_searches_are_read_only(staff_client, some_data):
    url = admin_url(JobSearch, "add")
    assert staff_client.get(url).status_code == 403


# ------------------------------------------------------------------- users
def test_user_list_shows_roles_and_filters_by_them(
    staff_client, make_employer, make_candidate
):
    make_employer("acme")
    make_candidate("sara")
    User.objects.create_user("nobody", "nobody@example.com", "pw")
    url = admin_url(User, "changelist")

    page = staff_client.get(url).content.decode()
    for label in ("Superuser", "Employer", "Candidate", "No profile"):
        assert label in page, label

    def usernames(**params) -> set[str]:
        response = staff_client.get(url, params)
        assert response.status_code == 200
        return {u.username for u in response.context["cl"].result_list}

    assert usernames(role="employer") == {"acme"}
    assert usernames(role="candidate") == {"sara"}
    assert usernames(role="staff") == {"root"}
    assert usernames(role="none") == {"nobody"}


def test_user_search_finds_people_by_their_profile(
    staff_client, make_employer, make_candidate
):
    make_employer("acme", city="Tabriz")
    make_candidate("sara")
    url = admin_url(User, "changelist")

    response = staff_client.get(url, {"q": "acme"})
    assert [u.username for u in response.context["cl"].result_list] == ["acme"]
    response = staff_client.get(url, {"q": "sara test"})  # first + last name
    assert [u.username for u in response.context["cl"].result_list] == ["sara"]


def test_user_page_shows_the_profile_and_actions_deactivate_others(
    staff_client, make_employer, make_candidate
):
    employer = make_employer("acme")
    candidate = make_candidate("sara")

    page = staff_client.get(admin_url(User, "change", employer.user.pk))
    assert page.status_code == 200
    assert "hr@acme.example.com" in page.content.decode()  # the employer inline
    assert staff_client.get(admin_url(User, "add")).status_code == 200

    root = User.objects.get(username="root")
    response = staff_client.post(
        admin_url(User, "changelist"),
        {
            "action": "deactivate_users",
            "_selected_action": [root.pk, candidate.user.pk],
        },
        follow=True,
    )
    assert response.status_code == 200
    root.refresh_from_db()
    candidate.user.refresh_from_db()
    assert root.is_active  # you cannot lock yourself out
    assert not candidate.user.is_active

    staff_client.post(
        admin_url(User, "changelist"),
        {"action": "activate_users", "_selected_action": [candidate.user.pk]},
    )
    candidate.user.refresh_from_db()
    assert candidate.user.is_active


def test_posting_search_uses_the_site_search(staff_client, make_employer, make_posting):
    acme = make_employer("acme")
    make_posting(acme, "Senior Python developer", location="Berlin")
    make_posting(acme, "Java developer")
    url = admin_url(JobPosting, "changelist")

    def found(term: str) -> list[str]:
        response = staff_client.get(url, {"q": term})
        assert response.status_code == 200
        return [p.title for p in response.context["cl"].result_list]

    assert found("developer python") == ["Senior Python developer"]
    assert found("berlin acme") == ["Senior Python developer"]
    assert found("developer") != []


@pytest.fixture
def postings(make_employer, make_posting):
    employer = make_employer("cafe")
    return {
        "open": make_posting(employer, "Open one", is_urgent=True, pay_period="hour"),
        "closed": make_posting(employer, "Closed one", is_active=False),
        "expired": make_posting(employer, "Expired one", deadline="2000-01-01"),
    }


def _titles(response) -> set[str]:
    return {p.title for p in response.context["cl"].result_list}


def test_posting_state_filter_follows_the_site_rules(staff_client, postings):
    url = admin_url(JobPosting, "changelist")

    assert _titles(staff_client.get(url, {"state": "open"})) == {"Open one"}
    assert _titles(staff_client.get(url, {"state": "closed"})) == {"Closed one"}
    assert _titles(staff_client.get(url, {"state": "expired"})) == {"Expired one"}
    assert len(_titles(staff_client.get(url))) == 3


def test_changelist_tabs_filter_postings_and_applications(
    staff_client, postings, some_data
):
    url = admin_url(JobPosting, "changelist")

    for query, expected in (
        ("?is_urgent__exact=1", {"Open one"}),
        ("?pay_period__exact=hour", {"Open one"}),
    ):
        response = staff_client.get(url + query)
        assert response.status_code == 200
        assert _titles(response) == expected
        assert "Hiring urgently" in response.content.decode()  # the tab itself

    applications = admin_url(Application, "changelist")
    accepted = staff_client.get(applications + "?status__exact=accepted")
    pending = staff_client.get(applications + "?status__exact=pending")
    assert accepted.status_code == pending.status_code == 200
    assert len(accepted.context["cl"].result_list) == 1
    assert len(pending.context["cl"].result_list) == 0


def test_posting_bulk_actions_update_the_postings_and_the_card_cache_key(
    staff_client, postings
):
    url = admin_url(JobPosting, "changelist")
    posting = postings["open"]
    before = posting.updated_at

    def run(action: str) -> None:
        response = staff_client.post(
            url, {"action": action, "_selected_action": [posting.pk]}
        )
        assert response.status_code == 302
        posting.refresh_from_db()

    run("close_postings")
    assert not posting.is_active
    run("reopen_postings")
    assert posting.is_active
    run("clear_urgent")
    assert not posting.is_urgent
    run("mark_urgent")
    assert posting.is_urgent
    assert posting.updated_at > before


def test_posting_page_shows_the_sections_and_pay_in_the_list(staff_client, postings):
    posting = postings["open"]
    JobPosting.objects.filter(pk=posting.pk).update(salary_min=15, salary_max=18)

    staff_client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
    page = staff_client.get(
        admin_url(JobPosting, "change", posting.pk)
    ).content.decode()
    listing = staff_client.get(admin_url(JobPosting, "changelist")).content.decode()

    for text in ("Pay", "Terms", "Visibility", "Requirements"):
        assert text in page
    assert "15 - 18" in listing
