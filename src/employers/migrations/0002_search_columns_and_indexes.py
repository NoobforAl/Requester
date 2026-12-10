"""Job search columns, one skill per name whatever the case, and a deadline index.

Three steps, in this order, because each needs the one before:

1. add the ``search_*`` columns and fill them for the postings that exist;
2. merge skills whose names differ only by case ("Python" / "python"): their links
   move to the oldest one, so the unique constraint can be created;
3. create the index and the case-insensitive unique constraint.
"""

import django.db.models.functions.text
from django.db import migrations, models

from employers import search

BATCH = 500
#: (app, model) of every model with a ``skills`` many-to-many to Skill.
SKILL_USERS = (
    ("employers", "JobPosting"),
    ("candidates", "Candidate"),
    ("candidates", "JobAlert"),
    ("candidates", "JobSearch"),
)


def fill_search_columns(apps, schema_editor):
    JobPosting = apps.get_model("employers", "JobPosting")
    db = schema_editor.connection.alias
    rows = (
        JobPosting.objects.using(db)
        .select_related("employer")
        .prefetch_related("skills")
        .order_by("pk")
    )
    batch = []
    for posting in rows.iterator(chunk_size=BATCH):
        posting.search_title = search.build_search_title(posting.title)
        posting.search_location = search.build_search_location(
            posting.location, posting.country
        )
        posting.search_text = search.build_search_text(
            title=posting.title,
            employer_name=posting.employer.name,
            skills=[skill.name for skill in posting.skills.all()],
            location=posting.location,
            country=posting.country,
            description=posting.description,
        )
        batch.append(posting)
        if len(batch) >= BATCH:
            JobPosting.objects.using(db).bulk_update(
                batch, ["search_title", "search_location", "search_text"]
            )
            batch = []
    if batch:
        JobPosting.objects.using(db).bulk_update(
            batch, ["search_title", "search_location", "search_text"]
        )


def merge_duplicate_skills(apps, schema_editor):
    db = schema_editor.connection.alias
    Skill = apps.get_model("employers", "Skill")
    keepers: dict[str, object] = {}
    for skill in Skill.objects.using(db).order_by("pk"):
        key = skill.name.strip().casefold()
        keeper = keepers.setdefault(key, skill)
        if keeper.pk == skill.pk:
            continue
        for app_label, model_name in SKILL_USERS:
            model = apps.get_model(app_label, model_name)
            through = model.skills.through
            owner = model._meta.model_name  # the FK to the owner is named like it
            for link in through.objects.using(db).filter(skill_id=skill.pk):
                owner_id = getattr(link, f"{owner}_id")
                if through.objects.using(db).filter(
                    **{f"{owner}_id": owner_id, "skill_id": keeper.pk}
                ).exists():
                    link.delete()
                else:
                    link.skill_id = keeper.pk
                    link.save(update_fields=["skill"])
        skill.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("employers", "0001_initial"),
        # The merge moves links of these models' ``skills`` fields.
        ("candidates", "0002_job_search"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobposting",
            name="search_location",
            field=models.TextField(blank=True, default="", editable=False),
        ),
        migrations.AddField(
            model_name="jobposting",
            name="search_text",
            field=models.TextField(blank=True, default="", editable=False),
        ),
        migrations.AddField(
            model_name="jobposting",
            name="search_title",
            field=models.TextField(blank=True, default="", editable=False),
        ),
        migrations.RunPython(fill_search_columns, migrations.RunPython.noop),
        migrations.RunPython(merge_duplicate_skills, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="jobposting",
            index=models.Index(fields=["deadline"], name="posting_deadline_idx"),
        ),
        migrations.AddConstraint(
            model_name="skill",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("name"),
                name="unique_skill_name_ci",
            ),
        ),
    ]
