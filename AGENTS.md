# AGENTS.md

Single source of truth: [docs/PROJECT_SOURCE.md](docs/PROJECT_SOURCE.md). Read it before you write code.

- Do not add features outside scope (PROJECT_SOURCE §2.3).
- Change the schema only with a new numbered file in `database/migrations/`. Never edit an existing migration.
- If a rule is ambiguous, add it to [product/open-questions.md](product/open-questions.md), apply the safest default, and state it in the PR.
- Backend commands (run in `backend/`): `uv sync`, `uv run pytest`, `uv run ruff check`, `uv run mypy`.
- Commit format: `feat(transport): issue note endpoint (BR-NOTE-03)`.
