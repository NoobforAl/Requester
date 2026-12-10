"""The hiring side: employers, their job postings and the skills they use."""

from collections.abc import Iterable
from functools import reduce
from operator import add
from typing import TYPE_CHECKING, Any, Self

from django.conf import settings
from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from . import search as text_search


class Currency(models.TextChoices):
    IRR = "IRR", _("Iranian rial (IRR)")
    USD = "USD", _("US dollar (USD)")
    EUR = "EUR", _("Euro (EUR)")
    GBP = "GBP", _("Pound sterling (GBP)")
    RUB = "RUB", _("Russian ruble (RUB)")
    CNY = "CNY", _("Chinese yuan (CNY)")
    AED = "AED", _("UAE dirham (AED)")


class Category(models.TextChoices):
    """The kind of work, for browsing. Blank means "not set"."""

    RETAIL = "retail", _("Retail")
    HOSPITALITY = "hospitality", _("Restaurants and hospitality")
    DELIVERY = "delivery", _("Delivery and transport")
    CLEANING = "cleaning", _("Cleaning and maintenance")
    CONSTRUCTION = "construction", _("Construction and labor")
    WAREHOUSE = "warehouse", _("Warehouse and factory")
    HEALTHCARE = "healthcare", _("Healthcare and care")
    SERVICE = "service", _("Customer service and sales")
    OFFICE = "office", _("Office and administration")
    TECH = "tech", _("Software and IT")
    EDUCATION = "education", _("Education and training")
    OTHER = "other", _("Other")


class PayPeriod(models.TextChoices):
    """What a posting's salary range is per: an hourly wage or a monthly salary."""

    HOUR = "hour", _("Per hour")
    DAY = "day", _("Per day")
    WEEK = "week", _("Per week")
    MONTH = "month", _("Per month")
    YEAR = "year", _("Per year")


class WorkMode(models.TextChoices):
    ONSITE = "onsite", _("On-site")
    HYBRID = "hybrid", _("Hybrid")
    REMOTE = "remote", _("Remote")


class Employer(models.Model):
    """A company that publishes job postings (formerly ``Offer``)."""

    class Size(models.TextChoices):
        TINY = "1-10", _("1-10 employees")
        SMALL = "11-50", _("11-50 employees")
        MEDIUM = "51-200", _("51-200 employees")
        LARGE = "201-1000", _("201-1000 employees")
        ENTERPRISE = "1000+", _("More than 1000 employees")

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, verbose_name=_("User"), related_name="employer"
    )
    name = models.CharField(max_length=100, verbose_name=_("Company name"))
    contact_email = models.EmailField(unique=True, verbose_name=_("Company email"))
    description = models.TextField(
        blank=True, default="", verbose_name=_("Description")
    )
    website = models.URLField(blank=True, default="", verbose_name=_("Website"))
    industry = models.CharField(
        max_length=80, blank=True, default="", verbose_name=_("Industry")
    )
    size = models.CharField(
        max_length=10,
        choices=Size,
        blank=True,
        default="",
        verbose_name=_("Company size"),
    )
    city = models.CharField(
        max_length=80, blank=True, default="", verbose_name=_("City")
    )
    language = models.CharField(
        max_length=7,
        choices=settings.LANGUAGES,
        default=settings.LANGUAGE_CODE,
        verbose_name=_("Preferred language"),
        help_text=_("Language of reports and e-mails sent to the company."),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Employer")
        verbose_name_plural = _("Employers")
        ordering = ("name",)
        constraints = (
            models.UniqueConstraint(
                Lower("contact_email"), name="unique_employer_contact_email_ci"
            ),
        )

    def __str__(self):
        return f"{self.user.username} ({self.name})"


class Skill(models.Model):
    """A skill or topic that postings ask for and candidates have (formerly ``Tag``)."""

    name = models.CharField(max_length=50, unique=True, verbose_name=_("Skill name"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Skill")
        verbose_name_plural = _("Skills")
        ordering = ("name",)
        constraints = (
            # "Python" and "python" are one skill on every database (MariaDB already
            # compares case-insensitively, SQLite does not).
            models.UniqueConstraint(Lower("name"), name="unique_skill_name_ci"),
        )

    def __str__(self):
        return self.name


class JobPostingQuerySet(models.QuerySet["JobPosting"]):
    def open(self) -> Self:
        """Postings a candidate can still apply to: active and not past the deadline."""
        return self.filter(is_active=True).filter(
            Q(deadline__isnull=True) | Q(deadline__gte=timezone.localdate())
        )

    def search(  # noqa: PLR0913 - one keyword per filter on the job list
        self,
        query: str = "",
        *,
        location: str = "",
        work_mode: str = "",
        employment_type: str = "",
        seniority: str = "",
        min_salary: int | None = None,
        skills: Iterable["Skill | int"] = (),
        remote_only: bool = False,
        category: str = "",
        pay_period: str = "",
        no_experience: bool = False,
    ) -> Self:
        """Filter the list shown to candidates. Blank filters are ignored.

        Every word of ``query`` must appear somewhere in the posting (title,
        company, skills, city, description), in any order; ``employers.search``
        explains the text handling. ``location`` matches the city or country.
        """
        postings = self
        for term in text_search.tokenize(query):
            postings = postings.filter(search_text__contains=term)
        location_term = text_search.normalize(location)
        if location_term:
            postings = postings.filter(search_location__contains=location_term)
        if remote_only:
            work_mode = WorkMode.REMOTE
        if work_mode:
            postings = postings.filter(work_mode=work_mode)
        if employment_type:
            postings = postings.filter(employment_type=employment_type)
        if seniority:
            postings = postings.filter(seniority=seniority)
        if category:
            postings = postings.filter(category=category)
        if pay_period:
            postings = postings.filter(pay_period=pay_period)
        if no_experience:
            postings = postings.filter(
                Q(min_experience_years__isnull=True) | Q(min_experience_years=0)
            )
        if min_salary:
            # An amount only means something within one pay period (20 per hour is
            # not 20 per month): pick a ``pay_period`` together with it. Without
            # one, every posting is compared by its number.
            postings = postings.filter(
                Q(salary_max__gte=min_salary)
                | Q(salary_max__isnull=True, salary_min__gte=min_salary)
            )
        skill_ids = [
            skill.pk if isinstance(skill, Skill) else skill for skill in skills
        ]
        if skill_ids:
            postings = postings.filter(skills__in=skill_ids).distinct()
        return postings

    def with_relevance(self, query: str) -> Self:
        """Add ``relevance`` (higher is better) for ordering a ``search(query)``.

        A word in the title counts 3, the whole phrase in the title 2 more. The
        postings are already filtered, so this only ranks them.
        """
        terms = text_search.tokenize(query)
        parts: list[Any] = [
            Case(
                When(search_title__contains=term, then=Value(3)),
                default=Value(0),
                output_field=IntegerField(),
            )
            for term in terms
        ]
        if len(terms) > 1:
            parts.append(
                Case(
                    When(search_title__contains=" ".join(terms), then=Value(2)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            )
        if not parts:
            return self.annotate(relevance=Value(0, output_field=IntegerField()))
        return self.annotate(relevance=reduce(add, parts))


def refresh_search_columns(
    postings: "models.QuerySet[JobPosting]", batch_size: int = 500
) -> int:
    """Rebuild the search columns of ``postings``; returns how many.

    For rows made by ``bulk_create`` (which skips ``save()``), for a new
    normalisation rule, and for the signals in ``employers.signals``.
    """
    rows = postings.select_related("employer").prefetch_related("skills")
    batch: list[JobPosting] = []
    count = 0
    for posting in rows.order_by("pk").iterator(chunk_size=batch_size):
        names = [skill.name for skill in posting.skills.all()]
        for name, value in posting.build_search_columns(names).items():
            setattr(posting, name, value)
        batch.append(posting)
        if len(batch) >= batch_size:
            JobPosting.objects.bulk_update(batch, list(JobPosting.SEARCH_COLUMNS))
            count += len(batch)
            batch = []
    if batch:
        JobPosting.objects.bulk_update(batch, list(JobPosting.SEARCH_COLUMNS))
        count += len(batch)
    return count


class JobPostingManager(models.Manager["JobPosting"]):
    """``JobPosting.objects``: the queryset methods, also on the manager.

    A real class instead of ``JobPostingQuerySet.as_manager()``: that one is built
    at runtime, so editors without the django-stubs mypy plugin (Pylance/Pyright)
    reported "Cannot access attribute 'open'". Related managers
    (``employer.postings``) are subclasses of this one and get the methods too.
    """

    def get_queryset(self) -> JobPostingQuerySet:
        return JobPostingQuerySet(self.model, using=self._db)

    def open(self) -> JobPostingQuerySet:
        return self.get_queryset().open()

    def with_relevance(self, query: str) -> JobPostingQuerySet:
        return self.get_queryset().with_relevance(query)

    def search(  # noqa: PLR0913 - same keywords as JobPostingQuerySet.search
        self,
        query: str = "",
        *,
        location: str = "",
        work_mode: str = "",
        employment_type: str = "",
        seniority: str = "",
        min_salary: int | None = None,
        skills: Iterable["Skill | int"] = (),
        remote_only: bool = False,
        category: str = "",
        pay_period: str = "",
        no_experience: bool = False,
    ) -> JobPostingQuerySet:
        return self.get_queryset().search(
            query,
            location=location,
            work_mode=work_mode,
            employment_type=employment_type,
            seniority=seniority,
            min_salary=min_salary,
            skills=skills,
            remote_only=remote_only,
            category=category,
            pay_period=pay_period,
            no_experience=no_experience,
        )


class JobPosting(models.Model):
    """A job an employer is hiring for (formerly ``Job``)."""

    class EmploymentType(models.TextChoices):
        FULL_TIME = "full_time", _("Full-time")
        PART_TIME = "part_time", _("Part-time")
        CONTRACT = "contract", _("Contract")
        INTERNSHIP = "internship", _("Internship")
        FREELANCE = "freelance", _("Freelance")
        TEMPORARY = "temporary", _("Temporary")
        SEASONAL = "seasonal", _("Seasonal")

    class Seniority(models.TextChoices):
        INTERN = "intern", _("Intern")
        JUNIOR = "junior", _("Junior")
        MID = "mid", _("Mid-level")
        SENIOR = "senior", _("Senior")
        LEAD = "lead", _("Lead / Manager")

    title = models.CharField(max_length=100, verbose_name=_("Job title"))
    description = models.TextField(verbose_name=_("Description"))
    skills = models.ManyToManyField(
        Skill, blank=True, related_name="postings", verbose_name=_("Skills")
    )
    employer = models.ForeignKey(
        Employer,
        on_delete=models.CASCADE,
        related_name="postings",
        verbose_name=_("Employer"),
    )
    location = models.CharField(
        max_length=80, blank=True, default="", db_index=True, verbose_name=_("City")
    )
    country = models.CharField(
        max_length=80, blank=True, default="", verbose_name=_("Country")
    )
    work_mode = models.CharField(
        max_length=10,
        choices=WorkMode,
        default=WorkMode.ONSITE,
        verbose_name=_("Work mode"),
    )
    employment_type = models.CharField(
        max_length=12,
        choices=EmploymentType,
        default=EmploymentType.FULL_TIME,
        verbose_name=_("Employment type"),
    )
    seniority = models.CharField(
        max_length=10,
        choices=Seniority,
        blank=True,
        default="",
        verbose_name=_("Seniority"),
    )
    category = models.CharField(
        max_length=12,
        choices=Category,
        blank=True,
        default="",
        verbose_name=_("Job category"),
    )
    salary_min = models.PositiveIntegerField(
        blank=True, null=True, verbose_name=_("Minimum salary")
    )
    salary_max = models.PositiveIntegerField(
        blank=True, null=True, verbose_name=_("Maximum salary")
    )
    salary_currency = models.CharField(
        max_length=3,
        choices=Currency,
        default=Currency.IRR,
        verbose_name=_("Salary currency"),
    )
    pay_period = models.CharField(
        max_length=5,
        choices=PayPeriod,
        default=PayPeriod.MONTH,
        verbose_name=_("Pay period"),
        help_text=_(
            "What the salary range is per: choose Per hour for an hourly wage."
        ),
    )
    schedule = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name=_("Working hours or shifts"),
        help_text=_("For example: Mon-Fri 9-17, or evening and weekend shifts."),
    )
    requirements = models.TextField(
        blank=True, default="", verbose_name=_("Requirements")
    )
    min_experience_years = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        validators=[MaxValueValidator(60)],
        verbose_name=_("Years of experience needed"),
        help_text=_("Leave empty or enter 0 when no experience is needed."),
    )
    is_urgent = models.BooleanField(
        default=False,
        verbose_name=_("Hiring urgently"),
        help_text=_("Shows an urgent badge on the posting."),
    )
    deadline = models.DateField(
        blank=True, null=True, verbose_name=_("Application deadline")
    )
    is_active = models.BooleanField(
        default=True, verbose_name=_("Accepting applications")
    )
    # What the job search looks through: normalised copies of the fields above
    # (employers.search), kept up to date by save() and the signals in signals.py.
    search_title = models.TextField(editable=False, blank=True, default="")
    search_location = models.TextField(editable=False, blank=True, default="")
    search_text = models.TextField(editable=False, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = JobPostingManager()

    # Added by Django at runtime. Declared for editors without the django-stubs mypy
    # plugin (Pylance/Pyright); the annotations do not create fields.
    id: int
    employer_id: int
    if TYPE_CHECKING:
        # Set per row by the candidate job list (candidates.views.Postings).
        match: int
        is_saved: bool
        # Cached card HTML (candidates.job_cache.attach_card_bodies).
        card_body: str

    class Meta:
        verbose_name = _("Job posting")
        verbose_name_plural = _("Job postings")
        ordering = ("-created_at", "-id")
        indexes = (
            models.Index(
                fields=["employer", "-created_at"], name="posting_employer_created_idx"
            ),
            models.Index(
                fields=["is_active", "-created_at"], name="posting_active_created_idx"
            ),
            models.Index(fields=["deadline"], name="posting_deadline_idx"),
            models.Index(fields=["category"], name="posting_category_idx"),
            models.Index(fields=["work_mode"], name="posting_work_mode_idx"),
            models.Index(fields=["employment_type"], name="posting_type_idx"),
        )
        constraints = (
            models.UniqueConstraint(
                fields=["title", "employer"], name="unique_posting_title_per_employer"
            ),
            models.CheckConstraint(
                condition=Q(salary_min__isnull=True)
                | Q(salary_max__isnull=True)
                | Q(salary_min__lte=F("salary_max")),
                name="posting_salary_min_lte_max",
            ),
        )

    def __str__(self):
        return f"{self.title} @ {self.employer.name}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        update_fields = kwargs.get("update_fields")
        if update_fields is None or self.SEARCH_SOURCES & set(update_fields):
            for name, value in self.build_search_columns().items():
                setattr(self, name, value)
            if update_fields is not None:
                kwargs["update_fields"] = [*update_fields, *self.SEARCH_COLUMNS]
        super().save(*args, **kwargs)

    #: Fields the search columns are built from; ``save(update_fields=...)`` that
    #: leaves them all out keeps the columns as they are.
    SEARCH_SOURCES = frozenset(
        {
            "title",
            "description",
            "requirements",
            "schedule",
            "location",
            "country",
            "employer",
            "employer_id",
        }
    )
    SEARCH_COLUMNS = ("search_title", "search_location", "search_text")

    def build_search_columns(self, skill_names: Iterable[str] | None = None) -> dict:
        """The values of ``SEARCH_COLUMNS`` for this posting."""
        if skill_names is None:
            skill_names = self.skills.values_list("name", flat=True) if self.pk else ()
        return {
            "search_title": text_search.build_search_title(self.title),
            "search_location": text_search.build_search_location(
                self.location, self.country
            ),
            "search_text": text_search.build_search_text(
                title=self.title,
                employer_name=self.employer.name,
                skills=skill_names,
                location=self.location,
                country=self.country,
                description=self.description,
                schedule=self.schedule,
                requirements=self.requirements,
            ),
        }

    @property
    def is_open(self) -> bool:
        """True while a candidate can still apply."""
        if not self.is_active:
            return False
        return self.deadline is None or self.deadline >= timezone.localdate()
