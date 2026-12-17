"""The job search: text normalisation, the search columns and the ranking."""

from importlib import import_module
from types import SimpleNamespace
from typing import Any

import pytest
from django.apps import apps
from django.urls import reverse

from employers.models import JobPosting, Skill, refresh_search_columns
from employers.search import normalize, tokenize

# The migration's module name starts with a digit, so it is loaded by name.
fill_module = import_module("employers.migrations.0002_search_columns_and_indexes")

# Persian written with the Persian letters, and the same words typed with the
# Arabic keyboard letters (ي and ك), which look the same.
PERSIAN_TITLE = "برنامه‌نویس پایتون"
ARABIC_KEYBOARD_QUERY = "برنامه نويس"


# ---------------------------------------------------------------- the text rules
def test_normalize_unifies_case_accents_digits_and_persian_letters():
    assert normalize("  Résumé   WRITER ") == "resume writer"
    assert normalize("۱۲٣") == "123"  # Persian and Arabic digits
    assert normalize("علي ك") == "علی ک"
    assert normalize("آب") == "اب"  # alef with madda -> alef
    assert normalize("a‌b") == "a b"  # zero-width non-joiner is a space
    assert normalize("") == ""


def test_tokenize_splits_dedupes_and_keeps_code_words_whole():
    assert tokenize('  "Python," (remote) C++ node.js python') == [
        "python",
        "remote",
        "c++",
        "node.js",
    ]
    assert tokenize("   ") == []
    assert len(tokenize(" ".join(f"w{i}" for i in range(30)))) == 8


# --------------------------------------------------------------------- filtering
@pytest.fixture
def employer(make_employer):
    return make_employer("acme")


def titles(queryset) -> list[str]:
    return sorted(queryset.values_list("title", flat=True))


@pytest.mark.django_db
def test_every_word_must_match_in_any_order(employer, make_posting):
    make_posting(employer, "Senior Python developer")
    make_posting(employer, "Java developer")

    assert titles(JobPosting.objects.search("developer python")) == [
        "Senior Python developer"
    ]
    assert titles(JobPosting.objects.search("python java")) == []
    assert len(titles(JobPosting.objects.search("DEVELOPER"))) == 2
    assert len(titles(JobPosting.objects.search(""))) == 2


@pytest.mark.django_db
def test_company_skills_city_and_description_are_searched(make_employer, make_posting):
    acme = make_employer("Zenith Labs")
    posting = make_posting(
        acme, "Analyst", location="Tabriz", description="Works with spreadsheets"
    )
    posting.skills.add(Skill.objects.create(name="Kubernetes"))

    for query in ("zenith", "kubernetes", "tabriz", "spreadsheets", "analyst tabriz"):
        assert titles(JobPosting.objects.search(query)) == ["Analyst"], query
    assert titles(JobPosting.objects.search("zenith berlin")) == []


@pytest.mark.django_db
def test_persian_text_is_found_with_arabic_keyboard_letters(employer, make_posting):
    make_posting(employer, PERSIAN_TITLE, location="اصفهان")

    assert titles(JobPosting.objects.search(ARABIC_KEYBOARD_QUERY)) == [PERSIAN_TITLE]
    # the city filter is normalised the same way (Arabic yeh in "isfahan")
    found = JobPosting.objects.search("", location="اصفهان")
    assert titles(found) == [PERSIAN_TITLE]


@pytest.mark.django_db
def test_the_location_filter_matches_city_or_country(employer, make_posting):
    make_posting(employer, "A", location="Berlin", country="Germany")
    make_posting(employer, "B", location="Munich", country="Germany")

    assert titles(JobPosting.objects.search("", location="germany")) == ["A", "B"]
    assert titles(JobPosting.objects.search("", location="BERLIN")) == ["A"]


@pytest.mark.django_db
def test_like_wildcards_in_the_query_are_literal(employer, make_posting):
    make_posting(employer, "100% remote")
    make_posting(employer, "Plain job")

    assert titles(JobPosting.objects.search("100%")) == ["100% remote"]
    assert titles(JobPosting.objects.search("_")) == []


# ------------------------------------------------------------------- ranking
@pytest.mark.django_db
def test_title_matches_rank_above_description_matches(employer, make_posting):
    make_posting(employer, "Office manager", description="python developer pays well")
    in_title = make_posting(employer, "Python developer")
    phrase = make_posting(employer, "Senior python developer team")
    words_apart = make_posting(employer, "Developer of python tools")

    # ``relevance`` is an annotation, which the type checker cannot see.
    postings: Any = JobPosting.objects.search("python developer").with_relevance(
        "python developer"
    )
    ranked = list(
        postings.order_by("-relevance", "-created_at", "-id").values_list(
            "title", "relevance"
        )
    )

    assert ranked == [
        (phrase.title, 8),  # both words and the whole phrase in the title
        (in_title.title, 8),  # same score: the newer posting comes first
        (words_apart.title, 6),  # both words in the title, not as a phrase
        ("Office manager", 0),  # only the description has the words
    ]


@pytest.mark.django_db
def test_the_job_list_ranks_by_relevance_unless_a_sort_is_chosen(
    make_candidate, employer, make_posting, client
):
    client.force_login(make_candidate("sara").user)
    make_posting(employer, "Python developer")  # older, the word is in the title
    make_posting(employer, "Office manager", description="python is used here")

    def order(**params):
        response = client.get(reverse("candidate_jobs"), params)
        assert response.status_code == 200
        return [p.title for p in response.context["postings"]]

    assert order(q="python") == ["Python developer", "Office manager"]
    assert order(q="python", sort="newest") == ["Office manager", "Python developer"]
    assert order() == ["Office manager", "Python developer"]  # no words: newest


# --------------------------------------------------- keeping the columns current
@pytest.mark.django_db
def test_new_and_edited_postings_are_searchable_at_once(employer, make_posting):
    posting = make_posting(employer, "Cook")
    assert titles(JobPosting.objects.search("chef")) == []

    posting.title = "Head chef"
    posting.save()
    assert titles(JobPosting.objects.search("chef")) == ["Head chef"]

    posting.description = "mediterranean kitchen"
    posting.save(update_fields=["description", "updated_at"])
    assert titles(JobPosting.objects.search("mediterranean")) == ["Head chef"]

    posting.is_active = False  # not a search field: the columns are left alone
    posting.save(update_fields=["is_active", "updated_at"])
    assert titles(JobPosting.objects.search("chef")) == ["Head chef"]


@pytest.mark.django_db
def test_skill_changes_reach_the_search(employer, make_posting):
    posting = make_posting(employer, "Engineer")
    python = Skill.objects.create(name="Python")

    posting.skills.add(python)
    assert titles(JobPosting.objects.search("python")) == ["Engineer"]

    python.name = "Rust"
    python.save()
    assert titles(JobPosting.objects.search("python")) == []
    assert titles(JobPosting.objects.search("rust")) == ["Engineer"]

    posting.skills.remove(python)
    assert titles(JobPosting.objects.search("rust")) == []

    posting.skills.add(python)
    python.postings.clear()  # from the skill's side
    assert titles(JobPosting.objects.search("rust")) == []

    posting.skills.add(python)
    python.delete()
    assert titles(JobPosting.objects.search("rust")) == []


@pytest.mark.django_db
def test_renaming_the_company_updates_its_postings(employer, make_posting):
    make_posting(employer, "Engineer")
    assert titles(JobPosting.objects.search("initech")) == []

    employer.name = "Initech"
    employer.save()

    assert titles(JobPosting.objects.search("initech")) == ["Engineer"]
    assert titles(JobPosting.objects.search("acme")) == []


@pytest.mark.django_db
def test_bulk_created_rows_get_their_columns_from_refresh(employer):
    JobPosting.objects.bulk_create(
        [JobPosting(title="Bulk welder", description="d", employer=employer)]
    )
    assert titles(JobPosting.objects.search("welder")) == []

    refreshed = refresh_search_columns(JobPosting.objects.filter(search_text=""))

    assert refreshed == 1
    assert titles(JobPosting.objects.search("welder")) == ["Bulk welder"]


@pytest.mark.django_db
def test_the_migration_backfill_fills_existing_rows(employer, make_posting):
    posting = make_posting(employer, "Old row")
    posting.skills.add(Skill.objects.create(name="Legacy"))
    JobPosting.objects.update(search_title="", search_text="", search_location="")

    schema_editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))
    fill_module.fill_search_columns(apps, schema_editor)

    assert titles(JobPosting.objects.search("old legacy acme")) == ["Old row"]


@pytest.mark.django_db(transaction=True)
def test_the_migration_merges_skills_that_differ_only_by_case():
    from django.db import connection  # noqa: PLC0415
    from django.db.migrations.executor import MigrationExecutor  # noqa: PLC0415

    if connection.vendor == "mysql":
        pytest.skip("MariaDB's collation already refuses names that differ by case")

    before = [("employers", "0001_initial")]
    after = [("employers", "0002_search_columns_and_indexes")]
    executor = MigrationExecutor(connection)
    executor.migrate(before)
    try:
        candidates = [("candidates", "0002_job_search")]
        loader = MigrationExecutor(connection).loader
        old = loader.project_state(before + candidates).apps
        User, Employer = (
            old.get_model("auth", "User"),
            old.get_model("employers", "Employer"),
        )
        Skill, Posting = (
            old.get_model("employers", "Skill"),
            old.get_model("employers", "JobPosting"),
        )
        Candidate = old.get_model("candidates", "Candidate")
        user = User.objects.create(username="boss")
        employer = Employer.objects.create(
            user=user, name="Acme", contact_email="hr@acme.example.com"
        )
        first = Posting.objects.create(title="One", description="d", employer=employer)
        second = Posting.objects.create(title="Two", description="d", employer=employer)
        python, lower, upper = (
            Skill.objects.create(name=name) for name in ("Python", "python", "PYTHON")
        )
        first.skills.add(python, lower)  # both spellings on one posting
        second.skills.add(lower)
        person = Candidate.objects.create(
            user=User.objects.create(username="sara"),
            first_name="S",
            last_name="T",
            email="s@example.com",
        )
        person.skills.add(upper)

        MigrationExecutor(connection).migrate(after)

        new = (
            MigrationExecutor(connection).loader.project_state(after + candidates).apps
        )
        skills = list(new.get_model("employers", "Skill").objects.all())
        assert [s.name for s in skills] == ["Python"]  # the oldest one is kept
        keeper = skills[0]
        postings = new.get_model("employers", "JobPosting").objects
        assert list(postings.get(title="One").skills.all()) == [keeper]
        assert list(postings.get(title="Two").skills.all()) == [keeper]
        candidate = new.get_model("candidates", "Candidate").objects.get()
        assert list(candidate.skills.all()) == [keeper]
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
