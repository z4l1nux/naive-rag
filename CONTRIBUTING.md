# Contributing

Thanks for taking a look. This project is a teaching lab and a starting point, so changes that make the code clearer, the behaviour more honest or the tests more useful are the most welcome. Features that add a lot of machinery are better discussed in an issue first.

## Set up

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync --extra rerank          # `--extra rerank` brings PyTorch; skip it unless you work on reranking
docker compose up -d postgres   # the integration tests use this database
cp .env.example .env            # Windows: copy .env.example .env
uv run uvicorn src.main:app --reload --port 3001
```

You do not need Ollama to develop or to run the tests: the suite replaces it with an in-process fake (`tests/fake_ollama.py`). You only need the real thing to see real answers in the UI.

## Before you open a pull request

```bash
uv run pytest                    # nearly 400 tests, under 30 s
uv run ruff check .
uv run ruff format --check .
```

CI runs the same checks on Python 3.12 and 3.13, builds the Docker image and starts the stack. It also runs Semgrep, TruffleHog and `vet`.

A few conventions:

- **A bug fix comes with a test that fails without it.** The easiest way to be sure is to revert the fix and watch the test fail.
- **Tests stay hermetic.** No network, no real LLM, and database tests use the throw-away databases from `tests/conftest.py`.
- **No credentials in test source, even fake ones.** TruffleHog flags a URL that carries a user and a password, in every commit of a pull request, and a later commit cannot clear it. Tests that need one build it at run time with `url_with_credentials` from `tests/helpers.py`.
- **All SQL goes through `psycopg.sql`.** No f-strings or `%` formatting with anything that came from a request.
- **New setting?** Read it in `src/config.py` and document it in `.env.example`; a test fails if you forget.
- **Be honest in the UI and the docs.** If a number is an estimate, say so, and say what it is an estimate of.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`fix(db): ...`, `docs: ...`). Write them in English.

## Features and specs

Larger features start as a short written spec in `specs/YYYY-MM-DD-<slug>/` (plan, requirements, validation), following [`skills/feature-spec`](skills/feature-spec/SKILL.md). Look at the existing ones for the level of detail.

## Reporting bugs

Open an issue with what you did, what you expected and what happened, plus the output of `GET /api/health` and the container or terminal log. For security problems, please follow [SECURITY.md](SECURITY.md) instead of opening a public issue.
