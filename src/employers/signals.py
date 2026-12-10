"""Keep ``JobPosting.updated_at`` and the search columns right when skills change.

The cached job cards (``candidates.job_cache``) are keyed by ``updated_at``. A
posting's own edits move it already; these signals cover the skills: adding or
removing a skill, and renaming or deleting a skill used by postings.

The job search reads ``JobPosting.search_*`` (``employers.search``). ``save()``
rebuilds them for the posting itself; the skill names and the company name come
from other tables, so changes there are handled here.
"""

from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver
from django.utils import timezone

from .models import Employer, JobPosting, Skill, refresh_search_columns


def touch(postings) -> None:
    """Move ``updated_at`` and rebuild the search columns of ``postings``."""
    ids = list(postings.values_list("pk", flat=True))
    if ids:
        _refresh(ids)


def _refresh(ids: list[int]) -> None:
    postings = JobPosting.objects.filter(pk__in=ids)
    postings.update(updated_at=timezone.now())
    refresh_search_columns(postings)


@receiver(m2m_changed, sender=JobPosting.skills.through)
def posting_skills_changed(sender, instance, action, reverse, pk_set, **kwargs):
    if action not in {"post_add", "post_remove", "post_clear", "pre_clear"}:
        return
    if not reverse:  # posting.skills.add(...): instance is the posting
        if action != "pre_clear":
            touch(JobPosting.objects.filter(pk=instance.pk))
    elif action == "pre_clear":  # skill.postings.clear(): remember them, they go
        instance._cleared_posting_ids = list(
            JobPosting.objects.filter(skills=instance).values_list("pk", flat=True)
        )
    elif action == "post_clear":
        _refresh(getattr(instance, "_cleared_posting_ids", []))
    elif pk_set:  # skill.postings.add/remove(...)
        touch(JobPosting.objects.filter(pk__in=pk_set))


@receiver(post_save, sender=Skill)
def skill_saved(sender, instance, created, raw=False, **kwargs):
    if not created and not raw:  # a rename shows on every card that has it
        touch(JobPosting.objects.filter(skills=instance))


@receiver(pre_delete, sender=Skill)
def skill_deleting(sender, instance, **kwargs):
    # The links are gone after the delete: remember the postings now.
    instance._deleted_posting_ids = list(
        JobPosting.objects.filter(skills=instance).values_list("pk", flat=True)
    )


@receiver(post_delete, sender=Skill)
def skill_deleted(sender, instance, **kwargs):
    _refresh(getattr(instance, "_deleted_posting_ids", []))


@receiver(post_save, sender=Employer)
def employer_saved(sender, instance, created, raw=False, **kwargs):
    """A renamed company must be found under its new name."""
    if created or raw:
        return
    refresh_search_columns(JobPosting.objects.filter(employer=instance))
