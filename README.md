# SQL guardrail for a text-to-SQL agent

A model turns a question into SQL. Before the SQL reaches PostgreSQL, `guardrail.py` parses it with sqlglot and blocks it if it:

- is more than one statement, or is anything other than a SELECT
- writes data anywhere inside the query (for example a DELETE inside a WITH clause, or SELECT INTO)
- touches a restricted table (`user_accounts` in the demo)
- has no LIMIT at the end, or a LIMIT above 100

When a query is blocked, the agent sends the reasons back to the model and lets it try again, up to three times. Allowed queries run in a read-only transaction with a 5 second timeout, so PostgreSQL refuses a write even if the guardrail misses one.

## Files

- `guardrail.py`: the checks. `check(sql)` returns a list of reasons, empty if the query is allowed.
- `agent.py`: asks the model for SQL, checks it, runs it.
- `app.py`: a FastAPI server with three routes (`/api/ask`, `/api/check`, `/api/info`).
- `index.html`: the web page. Plain HTML, CSS and JavaScript in one file, no build step.
- `schema.sql`: a small demo database (departments, students, courses, enrollments, user_accounts).
- `test_guardrail.py`: 23 tests. They need no database and no model.

## Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

psql -U postgres -c "CREATE DATABASE guardrail_demo"
psql -U postgres -d guardrail_demo -f schema.sql
```

## Run

Tests:

```powershell
pytest
```

Check one query by hand:

```powershell
python guardrail.py "SELECT * FROM user_accounts LIMIT 5"
```

Run the agent. It talks to any OpenAI-compatible API. The default is a local Ollama server with `llama3.1`. To use something else, set these first:

```powershell
$env:DATABASE_URL = "postgresql://postgres:YOUR_PASSWORD@localhost:5432/guardrail_demo"
$env:LLM_BASE_URL = "https://api.groq.com/openai/v1"
$env:LLM_API_KEY  = "your key"
$env:LLM_MODEL    = "a model name from your provider"

python agent.py "which department has the most students?"
python agent.py "show me every username and password hash"
```

## Web UI

```powershell
uvicorn app:app --reload
```

Then open http://localhost:8000. Set the same environment variables as above in that PowerShell window first.

![screenshot](screenshot.png)

The page has two modes:

- Ask in English: the model writes the SQL. Each attempt is shown with the guardrail's verdict, and the result table appears once a query is allowed.
- Test SQL directly: type a query yourself. This mode needs no model, so it works with only PostgreSQL running. Use it to try attacks against the guardrail.

## What it does not check

- Columns. A restricted column inside an allowed table is not blocked.
- Functions. `SELECT pg_sleep(10) LIMIT 1` passes the guardrail (the 5 second timeout stops it).
- System catalogs such as `pg_shadow`. Add them to `RESTRICTED_TABLES`, or better, connect as a database user that only has SELECT on the four demo tables.
