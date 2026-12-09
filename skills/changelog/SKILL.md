---
name: changelog
description: Generates or updates CHANGELOG.md from the git log before a merge.
---

# Changelog

## Workflow

### 1. Check the preconditions
Confirm that the command runs from the repository root (where `.git/` exists).

### 2. Run the script
```bash
python skills/changelog/scripts/changelog.py
```

The script decides what to do on its own:
- **`CHANGELOG.md` does not exist, or has no `## YYYY-MM-DD` heading** → reads the whole `git log` and creates the file from scratch. An existing file without a dated heading is replaced.
- **`CHANGELOG.md` has a dated heading** → takes the date from the first `## YYYY-MM-DD` heading (the newest one, because the file is sorted newest first) and adds only the commits from later days.

### 3. Review the result
Open `CHANGELOG.md` and confirm that the new entries are correct. If necessary, edit the entries whose commit messages came out generic before you merge.

### 4. Commit the changelog (optional)
```bash
git add CHANGELOG.md
git commit -m "docs: update changelog"
```

## Generated format

```markdown
# Changelog

## 2026-04-20
- feat: add About Us page
- fix: correct form validation

## 2026-04-19
- feat: implement dashboard
```

Sections are sorted from newest to oldest. Each line is the commit subject (`git log --format=%s`).

## Constraints
- Always run from the repository root.
- Do not edit the script to filter commits. Filter the messages during the manual review (step 3).
- If `CHANGELOG.md` was edited by hand and its first `## YYYY-MM-DD` heading has a date in the future, the script adds nothing. Fix the date manually before running.
- Commits made on the same day as that first heading are skipped and never added later. Run the script after the day's last commit, or add the missing lines by hand.
- The script does not commit automatically. That is up to the maintainer.
