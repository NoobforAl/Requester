from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils import timezone
from unfold.contrib.filters.admin import (
    ChoicesDropdownFilter,
    DropdownFilter,
    RangeDateFilter,
    RangeNumericFilter,
)
from unfold.decorators import action, display

from requester.unfold_admin import ModelAdmin, RangeDateTimeFilter

from .models import Category, Employer, JobPosting, Skill
from .templatetags.filters import salary_label

#: Category -> label colour in the posting list.
CATEGORY_COLORS = {
    Category.RETAIL: "info",
    Category.HOSPITALITY: "info",
    Category.DELIVERY: "info",
    Category.CLEANING: "info",
    Category.CONSTRUCTION: "info",
    Category.WAREHOUSE: "info",
    Category.HEALTHCARE: "success",
    Category.SERVICE: "info",
    Category.OFFICE: "warning",
    Category.TECH: "warning",
    Category.EDUCATION: "success",
    Category.OTHER: "info",
}


def open_q(prefix: str = "") -> Q:
    """``JobPosting.objects.open()`` as a Q, for counting through a relation."""
    return Q(**{f"{prefix}is_active": True}) & (
        Q(**{f"{prefix}deadline__isnull": True})
        | Q(**{f"{prefix}deadline__gte": timezone.localdate()})
    )


@admin.register(Employer)
class EmployerAdmin(ModelAdmin):
    list_display = (
        "name",
        "contact_email",
        "city",
        "industry",
        "open_jobs",
        "language",
    )
    list_filter = (("size", ChoicesDropdownFilter), ("language", ChoicesDropdownFilter))
    list_filter_submit = True
    search_fields = ("name", "contact_email", "user__username")
    autocomplete_fields = ("user",)
    readonly_fields = ("created_at", "updated_at")
    warn_unsaved_form = True

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(n_open=Count("postings", filter=open_q("postings__")))
        )

    @display(description="Open jobs", ordering="n_open")
    def open_jobs(self, obj) -> int:
        return obj.n_open


@admin.register(Skill)
class SkillAdmin(ModelAdmin):
    list_display = ("name", "jobs", "candidates")
    search_fields = ("name",)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                n_jobs=Count("postings", distinct=True),
                n_candidates=Count("candidates", distinct=True),
            )
        )

    @display(description="Job postings", ordering="n_jobs")
    def jobs(self, obj) -> int:
        return obj.n_jobs

    @display(description="Candidates", ordering="n_candidates")
    def candidates(self, obj) -> int:
        return obj.n_candidates


class StateFilter(DropdownFilter):
    """Open, closed by the employer or past the deadline, as on the site."""

    title = "State"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return [
            ("open", "Open"),
            ("closed", "Closed"),
            ("expired", "Past deadline"),
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if value == "open":
            return queryset.open()
        if value == "closed":
            return queryset.filter(is_active=False)
        if value == "expired":
            return queryset.filter(is_active=True, deadline__lt=timezone.localdate())
        return queryset


@admin.register(JobPosting)
class JobPostingAdmin(ModelAdmin):
    list_display = (
        "posting",
        "pay",
        "category_label",
        "urgent",
        "state",
        "applicants",
        "deadline",
    )
    list_display_links = ("posting",)
    list_filter = (
        StateFilter,
        ("category", ChoicesDropdownFilter),
        ("pay_period", ChoicesDropdownFilter),
        "is_urgent",
        "is_active",
        ("work_mode", ChoicesDropdownFilter),
        ("employment_type", ChoicesDropdownFilter),
        ("seniority", ChoicesDropdownFilter),
        ("salary_max", RangeNumericFilter),
        ("deadline", RangeDateFilter),
        ("created_at", RangeDateTimeFilter),
    )
    list_filter_submit = True
    # The box uses the site's own search (get_search_results); this entry only turns
    # it on, and tells autocomplete fields that postings can be searched.
    search_fields = ("title",)
    readonly_fields = ("created_at", "updated_at")
    list_select_related = ("employer",)
    autocomplete_fields = ("employer",)
    filter_horizontal = ("skills",)
    date_hierarchy = "created_at"
    warn_unsaved_form = True
    compressed_fields = True
    actions = ("close_postings", "reopen_postings", "mark_urgent", "clear_urgent")
    fieldsets = (
        (
            "Posting",
            {
                "fields": (
                    "employer",
                    "title",
                    "category",
                    "description",
                    "requirements",
                )
            },
        ),
        (
            "Terms",
            {
                "fields": (
                    ("employment_type", "work_mode"),
                    ("seniority", "min_experience_years"),
                    "schedule",
                    ("location", "country"),
                )
            },
        ),
        (
            "Pay",
            {
                "fields": (
                    ("salary_min", "salary_max"),
                    ("salary_currency", "pay_period"),
                )
            },
        ),
        (
            "Visibility",
            {"fields": (("is_active", "is_urgent"), "deadline", "skills")},
        ),
        ("History", {"fields": (("created_at", "updated_at"),)}),
    )

    def get_queryset(self, request):
        return (
            super().get_queryset(request).annotate(n_applications=Count("applications"))
        )

    def _set(self, request, queryset, **changes) -> None:
        # update() skips save(): move updated_at by hand, it keys the cached job cards.
        count = queryset.update(updated_at=timezone.now(), **changes)
        self.message_user(request, f"Updated {count} posting(s).", messages.SUCCESS)

    @action(description="Close selected postings", permissions=["change"])
    def close_postings(self, request, queryset):
        self._set(request, queryset, is_active=False)

    @action(description="Reopen selected postings", permissions=["change"])
    def reopen_postings(self, request, queryset):
        self._set(request, queryset, is_active=True)

    @action(description="Mark as hiring urgently", permissions=["change"])
    def mark_urgent(self, request, queryset):
        self._set(request, queryset, is_urgent=True)

    @action(description="Remove the urgent mark", permissions=["change"])
    def clear_urgent(self, request, queryset):
        self._set(request, queryset, is_urgent=False)

    def get_search_results(self, request, queryset, search_term):
        """Same rules as the candidates' search: every word, any order, any field."""
        if search_term.strip():
            queryset = queryset.search(search_term)
        return queryset, False

    @display(description="Job posting", header=True, ordering="title")
    def posting(self, obj):
        # Two lines (title, company and city) and the company's initials as the avatar.
        where = (
            f"{obj.employer.name} · {obj.location}"
            if obj.location
            else obj.employer.name
        )
        return obj.title, where, obj.employer.name[:2].upper()

    @display(description="Pay", ordering="salary_max")
    def pay(self, obj) -> str:
        return salary_label(obj) or "-"

    @display(description="Category", ordering="category", label=CATEGORY_COLORS)
    def category_label(self, obj):
        return (obj.category, obj.get_category_display()) if obj.category else ("", "-")

    @display(description="Urgent", ordering="is_urgent", boolean=True)
    def urgent(self, obj) -> bool:
        return obj.is_urgent

    @display(
        description="Status",
        label={"open": "success", "closed": "danger", "expired": "warning"},
    )
    def state(self, obj):
        if not obj.is_active:
            return "closed", "Closed"
        if not obj.is_open:
            return "expired", "Past deadline"
        return "open", "Open"

    @display(description="Applications", ordering="n_applications")
    def applicants(self, obj) -> int:
        return obj.n_applications
