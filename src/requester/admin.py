"""Admin site look and navigation (django-unfold), configured in Python only.

The theme itself is the ``UNFOLD`` setting (settings.py); this module holds the
callbacks it points at, and the auth models re-registered with Unfold's forms
(the stock ``UserAdmin`` would render unstyled). Imported from ``urls.py``,
because ``requester`` is the project package, not an installed app.
"""

import os

from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User
from django.db.models import Exists, OuterRef, QuerySet
from django.http import HttpRequest
from unfold.admin import StackedInline
from unfold.contrib.filters.admin import DropdownFilter
from unfold.decorators import action, display
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from applications.models import Application
from candidates.models import Candidate
from employers.models import Employer, JobPosting
from requester.unfold_admin import ModelAdmin, RangeDateTimeFilter

admin.site.unregister(User)
admin.site.unregister(Group)

#: Role of a user -> label color in the list. One role per user, the highest wins.
ROLE_COLORS = {
    "superuser": "danger",
    "staff": "warning",
    "employer": "info",
    "candidate": "success",
    "none": "warning",
}
YES_NO = {"yes": "success", "no": "danger"}


class RoleFilter(DropdownFilter):
    """Who is behind the account: a company, a job seeker, staff, or nobody yet."""

    title = "Role"
    parameter_name = "role"

    def lookups(self, request, model_admin):
        return [
            ("employer", "Employer"),
            ("candidate", "Candidate"),
            ("staff", "Staff"),
            ("none", "No profile"),
        ]

    def queryset(self, request, queryset):
        match self.value():
            case "employer":
                return queryset.filter(has_employer=True)
            case "candidate":
                return queryset.filter(has_candidate=True)
            case "staff":
                return queryset.filter(is_staff=True)
            case "none":
                return queryset.filter(
                    has_employer=False, has_candidate=False, is_staff=False
                )
        return queryset


class ProfileInline(StackedInline):
    """Read-only summary of the profile on the user page; edit it on its own page."""

    can_delete = False
    extra = 0
    max_num = 1
    show_change_link = True
    tab = True

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class EmployerInline(ProfileInline):
    model = Employer
    fields = ("name", "contact_email", "city", "industry", "size", "website")
    readonly_fields = fields


class CandidateInline(ProfileInline):
    model = Candidate
    fields = (
        "first_name",
        "last_name",
        "email",
        "city",
        "experience_years",
        "is_open_to_work",
    )
    readonly_fields = fields


@admin.register(User)
# Unfold documents this pairing; the stubs disagree on get_form's signature.
class UserAdmin(  # pyright: ignore[reportIncompatibleMethodOverride]
    BaseUserAdmin, ModelAdmin
):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm

    list_display = ("person", "role", "active", "last_login", "date_joined")
    list_filter = (
        RoleFilter,
        "is_active",
        "is_staff",
        "is_superuser",
        ("date_joined", RangeDateTimeFilter),
        ("last_login", RangeDateTimeFilter),
    )
    list_filter_submit = True
    search_fields = (
        "username",
        "email",
        "first_name",
        "last_name",
        "employer__name",
        "candidate__first_name",
        "candidate__last_name",
    )
    ordering = ("-date_joined",)
    actions = ("activate_users", "deactivate_users")
    warn_unsaved_form = True

    def get_queryset(self, request: HttpRequest) -> QuerySet[User]:
        # Two EXISTS columns instead of a join per row: the role of every user.
        return (
            super()
            .get_queryset(request)
            .annotate(
                has_employer=Exists(Employer.objects.filter(user=OuterRef("pk"))),
                has_candidate=Exists(Candidate.objects.filter(user=OuterRef("pk"))),
            )
        )

    def get_inlines(self, request: HttpRequest, obj: User | None):
        return (EmployerInline, CandidateInline) if obj else ()

    @display(description="User", header=True, ordering="username")
    def person(self, obj: User):
        # Two lines (name or login, e-mail) and the initials as the avatar.
        name = obj.get_full_name() or obj.username
        return name, obj.email, name[:2].upper()

    @display(description="Role", label=ROLE_COLORS)
    def role(self, obj):
        if obj.is_superuser:
            return "superuser", "Superuser"
        if obj.is_staff:
            return "staff", "Staff"
        if obj.has_employer:
            return "employer", "Employer"
        if obj.has_candidate:
            return "candidate", "Candidate"
        return "none", "No profile"

    @display(description="Active", ordering="is_active", label=YES_NO)
    def active(self, obj: User):
        return ("yes", "Yes") if obj.is_active else ("no", "No")

    @action(description="Activate selected users", permissions=["change"])
    def activate_users(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = queryset.update(is_active=True)
        self.message_user(request, f"{count} users activated.")

    @action(description="Deactivate selected users", permissions=["change"])
    def deactivate_users(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        # Never lock yourself out.
        count = queryset.exclude(pk=request.user.pk or 0).update(is_active=False)
        self.message_user(
            request,
            f"{count} users deactivated.",
            messages.SUCCESS if count else messages.WARNING,
        )


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass


#: APP_ENVIRONMENT -> badge color in the admin header, so nobody edits production
#: thinking it is a test site.
ENVIRONMENT_COLORS = {
    "production": "danger",
    "staging": "warning",
    "perf": "info",
    "development": "success",
}


def environment_callback(request: HttpRequest) -> list[str]:
    environment = os.environ.get("APP_ENVIRONMENT") or "development"
    return [environment.title(), ENVIRONMENT_COLORS.get(environment, "info")]


# Sidebar badges: small live counts next to a menu entry (one COUNT each).
def open_postings_badge(request: HttpRequest) -> int:
    return JobPosting.objects.open().count()


def pending_applications_badge(request: HttpRequest) -> int:
    return Application.objects.filter(status=Application.Status.PENDING).count()
