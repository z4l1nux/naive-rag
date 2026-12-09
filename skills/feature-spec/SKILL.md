---
name: feature-spec
description: Starts a new roadmap feature by creating a branch, interviewing the user and writing the spec in specs/.
---

# Feature Spec

## Workflow

### 1. Identify the next feature

Read `specs/roadmap.md`. Find the **first phase that contains at least one `[ ]` item** (not done). Extract the item's name to use as the slug for the branch and the directory.

Example: `- [ ] Post-retrieval re-ranking` → slug `reranking`

### 2. Create the branch

```bash
git checkout -b YYYY-MM-DD-<slug>
```

Use today's date in the `YYYY-MM-DD` format. Example: `2026-04-21-reranking`.

### 3. Interview the user (AskUserQuestion: 3 grouped questions)

Ask exactly **3 questions in a single call** before writing any file:

- **Scope**: What goes into the first PR for this feature? What stays out?
- **Decisions**: Are there technical constraints or preferences already decided? (e.g. a specific library, no new dependencies)
- **Context**: Are there concrete use cases or examples that should guide the implementation?

### 4. Read the project context (the "constitution")

Read in parallel:
- `specs/mission.md`
- `specs/tech-stack.md`

Use the content to make sure the spec is consistent with the existing principles and stack.

### 5. Create the spec directory

```
specs/YYYY-MM-DD-<slug>/
├── plan.md          tasks to implement, in order
├── requirements.md  decisions and their rationale
└── validation.md    how to check that it works
```

**`plan.md`**: a list of `[ ]` tasks, ordered by implementation sequence. Each task must reference the file or module that will be created or modified.

**`requirements.md`**: for each non-obvious decision: what was decided, why, and what was discarded.

**`validation.md`**: smoke tests with `curl` or other concrete commands, covering the happy path and the expected error cases.

## Constraints
- Never write the spec files before completing step 3 (the interview).
- The 3 questions must be sent in **a single** `AskUserQuestion` call.
- The spec must be consistent with `specs/mission.md`: nothing that contradicts the project's principles.
- Do not add dependencies that contradict `specs/tech-stack.md` without justifying them in `requirements.md`.
- Do not implement code in this skill. It ends with the three spec files created.
