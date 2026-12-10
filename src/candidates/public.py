"""The pages anyone can open without signing in: the home page data, the job list
and one job. Applying, saving and the match score still need a candidate account.

A signed-in candidate who opens a public job URL is sent to the same page inside the
candidate area, so there is one place to apply from.
"""

from django.db.models import Count, prefetch_related_objects
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from employers.models import Category, JobPosting
from requester.portal import has_profile

from . import job_cache
from .form import quick_filters
from .views import search_page

#: How many cards and category tiles the home page shows.
HOME_JOBS = 6
HOME_CATEGORIES = 8


def popular_categories(limit: int = HOME_CATEGORIES) -> list[dict]:
    """Categories that have open jobs, the busiest first: ``{value, label, count}``."""
    rows = (
        JobPosting.objects.open()
        .exclude(category="")
        .values("category")
        .annotate(count=Count("id"))
        .order_by("-count", "category")[:limit]
    )
    return [
        {
            "value": row["category"],
            "label": Category(row["category"]).label,
            "count": row["count"],
        }
        for row in rows
    ]


def home_context() -> dict:
    """What the landing page shows: real postings only, nothing made up.

    ``featured`` are the newest urgent postings and ``recent`` the newest ones;
    both are empty on a site without open jobs, and the template then hides them.
    """
    base = JobPosting.objects.open().select_related("employer")
    featured = list(base.filter(is_urgent=True).order_by("-created_at", "-id")[:3])
    recent = list(base.order_by("-created_at", "-id")[:HOME_JOBS])
    # One query for the skills of both lists, whether or not any posting is urgent.
    prefetch_related_objects([*featured, *recent], "skills")
    job_cache.attach_card_bodies([*featured, *recent])
    return {
        "categories": popular_categories(),
        "featured": featured,
        "recent": recent,
        "quick_filters": quick_filters(),
    }


def public_jobs(req: HttpRequest) -> HttpResponse:
    if has_profile(req.user, "candidate"):
        query = req.META.get("QUERY_STRING", "")
        return redirect(reverse("candidate_jobs") + (f"?{query}" if query else ""))

    form, page = search_page(req)
    job_cache.attach_card_bodies(page)
    params = req.GET.copy()
    params.pop("page", None)
    return render(
        req,
        "assets/public_jobs.html",
        {
            "postings": page,
            "filter_form": form,
            "query_string": params.urlencode(),
            "quick_filters": quick_filters(),
        },
    )


def public_job(req: HttpRequest, pk: int) -> HttpResponse:
    if has_profile(req.user, "candidate"):
        return redirect("candidate_job", pk=pk)

    posting = (
        JobPosting.objects.select_related("employer")
        .prefetch_related("skills")
        .filter(pk=pk)
        .first()
    )
    if posting is None:
        raise Http404
    return render(
        req,
        "assets/public_job.html",
        {
            "posting": posting,
            "employer": posting.employer,
            "login_url": reverse("candidate_login"),
            "register_url": reverse("candidate_register"),
        },
    )
