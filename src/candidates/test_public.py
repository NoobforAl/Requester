"""The pages open to everyone (home, /jobs/, one job) and the hourly-work fields."""

import pytest
from django.urls import reverse
from django.utils import translation

from employers.models import JobPosting
from employers.templatetags.filters import salary_label

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def english(client):
    """The site defaults to Persian; these tests read English text."""
    client.defaults["HTTP_ACCEPT_LANGUAGE"] = "en"


@pytest.fixture
def hourly(make_employer, make_posting):
    employer = make_employer("cafe")
    return make_posting(
        employer,
        "Barista",
        category="hospitality",
        employment_type="part_time",
        pay_period="hour",
        salary_min=15,
        salary_max=18,
        salary_currency="USD",
        schedule="Weekend morning shifts",
        requirements="Friendly and on time",
        min_experience_years=0,
        is_urgent=True,
        location="Austin",
    )


def test_home_without_jobs_shows_the_search_and_no_made_up_content(client):
    response = client.get(reverse("home"))

    html = response.content.decode()
    assert response.status_code == 200
    assert 'name="q"' in html
    assert "Popular categories" not in html
    assert "Newly posted jobs" not in html
    assert reverse("candidate_dashboard") in html
    assert reverse("employer_dashboard") in html


def test_home_shows_real_open_jobs_and_their_categories(client, hourly, make_posting):
    closed = make_posting(hourly.employer, "Closed role", category="retail")
    JobPosting.objects.filter(pk=closed.pk).update(is_active=False)

    html = client.get(reverse("home")).content.decode()

    assert "Barista" in html
    assert "Hiring urgently" in html
    assert f"category={hourly.category}" in html
    assert "Closed role" not in html
    assert "category=retail" not in html


def test_public_list_filters_by_pay_period_category_and_experience(
    client, hourly, make_posting
):
    make_posting(
        hourly.employer, "Accountant", category="office", min_experience_years=5
    )
    url = reverse("jobs")

    def titles(**params):
        response = client.get(url, params)
        return {p.title for p in response.context["postings"]}

    assert titles() == {"Barista", "Accountant"}
    assert titles(pay_period="hour") == {"Barista"}
    assert titles(category="office") == {"Accountant"}
    assert titles(no_experience="on") == {"Barista"}
    assert titles(employment_type="part_time") == {"Barista"}


def test_search_looks_in_the_schedule_and_requirements(client, hourly):
    url = reverse("jobs")

    assert client.get(url, {"q": "weekend morning"}).context["postings"]
    assert client.get(url, {"q": "friendly"}).context["postings"]
    assert not client.get(url, {"q": "nightshift"}).context["postings"]


def test_editing_the_schedule_updates_the_search_text(hourly):
    hourly.schedule = "Night shifts"
    hourly.save()

    assert JobPosting.objects.search("night").filter(pk=hourly.pk).exists()
    assert not JobPosting.objects.search("weekend").filter(pk=hourly.pk).exists()


def test_public_job_page_shows_pay_hours_and_hides_the_contact_email(client, hourly):
    response = client.get(reverse("job_detail", args=[hourly.pk]))

    html = response.content.decode()
    assert response.status_code == 200
    assert "15 - 18 USD" in html
    assert "Per hour" in html
    assert "Weekend morning shifts" in html
    assert "Friendly and on time" in html
    assert "No experience needed" in html
    assert hourly.employer.contact_email not in html
    assert reverse("candidate_login") in html


def test_public_job_page_of_a_closed_job_says_so(client, hourly):
    JobPosting.objects.filter(pk=hourly.pk).update(is_active=False)

    html = client.get(reverse("job_detail", args=[hourly.pk])).content.decode()

    assert "Applications closed" in html


def test_public_job_page_of_a_missing_job_is_a_404(client, db):
    assert client.get(reverse("job_detail", args=[999999])).status_code == 404


def test_signed_in_candidate_is_sent_to_the_candidate_area(
    client, make_candidate, hourly
):
    client.force_login(make_candidate("sara").user)

    jobs = client.get(reverse("jobs"), {"q": "barista", "pay_period": "hour"})
    job = client.get(reverse("job_detail", args=[hourly.pk]))

    assert jobs.status_code == 302
    assert jobs["Location"] == f"{reverse('candidate_jobs')}?q=barista&pay_period=hour"
    assert job.status_code == 302
    assert job["Location"] == reverse("candidate_job", args=[hourly.pk])


def test_candidate_list_uses_the_same_filters(client, make_candidate, hourly):
    client.force_login(make_candidate("sara").user)

    page = client.get(reverse("candidate_jobs"), {"pay_period": "month"})

    assert not page.context["postings"]
    assert "More filters" in client.get(reverse("candidate_jobs")).content.decode()


def test_salary_label_names_the_pay_period(hourly):
    with translation.override("en"):
        assert salary_label(hourly) == "15 - 18 USD · Per hour"
    with translation.override("de"):
        assert salary_label(hourly) == "15 - 18 USD · Pro Stunde"
