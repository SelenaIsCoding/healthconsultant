# Repository Guidelines

## Project Structure & Module Organization

The FastAPI application is in `backend/`; `backend/app.py` is its entry point. API routes live in `backend/api/`, orchestration in `backend/workflow/`, specialized behavior in `backend/agents/` and `backend/skills/`, retrieval in `backend/rag/`, and persistence adapters in `backend/db_utils/` and `backend/storage/`. The Vue 3 client is in `frontend/src/`, with its Express gateway in `frontend/server/`. Tests mirror these concerns under `test/`. Design notes belong in `docs/`; local knowledge files belong in the ignored `knowledge/` directory.

## Build, Test, and Development Commands

- `python -m pip install -r requirements.txt` installs backend dependencies.
- `cd frontend && npm install` installs frontend and gateway dependencies.
- `cd frontend && npm run dev` starts FastAPI on `:8787`, Express on `:3000`, and Vite on `:5173`.
- `python -m pytest test` runs the full Python suite; use a path such as `test/api/test_schemas.py` for focused runs.
- `cd frontend && npm run build` validates and builds the production client.
- `pre-commit run --all-files` runs formatting, lint, and hygiene checks.
- `docker compose up -d --build` builds and starts the production-style stack.

## Coding Style & Naming Conventions

Use four-space indentation and Black formatting for Python. Flake8 checks selected `E` rules via `.flake8`. Use `snake_case` for Python files, functions, and variables, and `PascalCase` for classes and Vue component filenames (for example, `App.vue`). JavaScript identifiers use `camelCase`. Keep workflow nodes small and shared Pydantic models centralized.

## Testing Guidelines

Name pytest files `test_*.py` and functions `test_*`; place them in the matching subsystem directory. No coverage threshold is configured, but routing, risk handling, authentication, workflow, document-processing, or retrieval changes should include focused regression tests. Database integration tests require `TEST_DATABASE_URL`; provider tests may require credentials and prepared data.

## Commit & Pull Request Guidelines

History uses short subjects and occasional prefixes such as `feat:`, `func:`, and `front:`. Prefer a clear imperative subject with a useful scope, for example `feat: add empty-retrieval fallback`. Keep commits focused. Pull requests should summarize behavior, list verification commands, link issues when applicable, and include screenshots for UI changes. Explicitly call out environment, schema, model, or knowledge-base changes.

## Security & Configuration

Copy `.env.example` to `.env` and never commit secrets, real patient data, private uploads, logs, databases, embeddings, or model artifacts. Use synthetic or anonymized fixtures in tests. Treat health responses as safety-sensitive: preserve emergency escalation behavior and avoid presenting generated output as diagnosis or prescribing advice.

## Agent skills

### Issue tracker
使用本地 Markdown 记录任务。见 docs/agents/issue-tracker.md。

### Triage labels
使用五个默认分流标签。见 docs/agents/triage-labels.md。

### Domain docs
全仓库共用一套领域术语和架构决策。见 docs/agents/domain.md。
