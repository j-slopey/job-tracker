The worker instructions ("briefs") the app sends to the resume engine. Edit freely; no Python change needed.

They are Python `string.Template` files: `${name}` placeholders are filled in by `jobtracker/resumes.py`, and a
literal dollar sign must be written as `$$`. A missing or misspelt placeholder fails the request loudly
(tests/test_briefs.py renders both files).

- `initial.md`: company, title, url, folder, notes, posting_copy
- `revision.md`: revision, company, title, url, folder, archived, feedback
