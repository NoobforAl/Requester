# Job search

The job list's search runs inside the application database (MariaDB in the
stack, SQLite for local development). There is no search server: the project
once copied its data to Elasticsearch for analytics, and that was removed to
keep the app light.

Code: `src/employers/search.py` (text rules), `src/employers/models.py`
(`JobPostingQuerySet.search`, `.with_relevance`, `refresh_search_columns`),
`src/employers/signals.py` (keeping the columns current).

## How a query is answered

1. The query is **normalised** and cut into words (`search.tokenize`, at most 8).
2. A posting matches when **every word** is found in its `search_text` column, in
   any order: `developer python` finds "Senior Python developer". A word is a
   substring, so `dev` also finds "developer".
   The text covers title, company, skills, city, country, working hours or shifts,
   description and requirements.
3. The `location` filter looks in `search_location` (city and country) the same way.
4. With words typed and no explicit sort, results are ordered by **relevance**:
   a word in the title counts 3, the whole phrase in the title 2 more, then the
   newest posting first. "Newest first", "Highest salary" and "Closing soon" are
   still there; with no words the list is newest first.

## Normalisation

The same function is applied to the stored text and to the query, so the match
does not depend on how something was typed:

| Rule | Example |
|---|---|
| lower case, Latin accents dropped | `Résumé` = `resume` |
| Arabic keyboard letters become Persian ones | `ي` = `ی`, `ك` = `ک`, `ة` = `ه` |
| alef variants and short vowels unified | `آ أ إ` = `ا` |
| zero-width non-joiner is a space | `می‌خواهم` = `می خواهم` |
| Persian and Arabic digits become ASCII | `۱۲۳` = `123` |
| `c++`, `c#` and `node.js` stay whole words | |

## The columns

`JobPosting.search_title`, `search_location` and `search_text` (title, company,
skills, city, country and description, normalised) are plain text columns, not
editable in forms or the admin. They are kept current by:

* `JobPosting.save()` (unless `update_fields` leaves out every searched field);
* signals: skills added, removed, cleared, renamed or deleted, and a renamed
  company;
* `refresh_search_columns(queryset)` after `bulk_create`, which skips `save()`
  (the Faker seeding and `import_legacy_data` call it);
* the migration `employers/0002`, which filled them for existing postings.

If you change the normalisation rules, rebuild every row once:

```bash
cd src && python manage.py shell -c "from employers.models import JobPosting, refresh_search_columns; print(refresh_search_columns(JobPosting.objects.all()))"
```

## Limits, on purpose

* Matching is a substring `LIKE` over one column, which is fast enough for
  thousands of postings on a small server but scans the table. If the table grows
  to hundreds of thousands of rows, add a MariaDB `FULLTEXT` index on
  `search_text` for the long words and keep this code for short ones.
* No stemming or typo correction ("developers" does not find "developer" when
  typed as is, but `developer` finds "developers").
* The pager's search results are cached for `JOB_SEARCH_CACHE_SECONDS`
  (`candidates/job_cache.py`).

## Other searches

* The employer's applicant list: every word must match the first name, last name
  or e-mail.
* The admin's job posting search box uses this same search.
