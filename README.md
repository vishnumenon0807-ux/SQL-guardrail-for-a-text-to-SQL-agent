# SQL guardrail for a text-to-SQL agent

A model turns a question into SQL. Before the SQL reaches PostgreSQL, `guardrail.py` parses it with sqlglot and checks it against 15 rules. A query is blocked if it:

1. is longer than 2,000 characters
2. cannot be parsed
3. is more than one statement
4. is anything other than a SELECT (or UNION / INTERSECT / EXCEPT)
5. writes data anywhere inside it (a DELETE inside a WITH clause, SELECT INTO)
6. locks rows (FOR UPDATE, FOR SHARE)
7. calls a function that is not on the allowlist (blocks pg_sleep, query_to_xml, lo_import, pg_read_file, version() and anything else not listed)
8. sorts by random()
9. uses a table that is not on the allowlist (blocks `user_accounts`, `pg_shadow`, `information_schema` and any schema other than public)
10. uses more than 4 table references
11. joins without a condition (CROSS JOIN, NATURAL JOIN, comma joins)
12. nests SELECTs more than 3 levels deep
13. reads a restricted column (`students.phone`), including through `SELECT *`, a subquery, or a whole-row reference
14. has no LIMIT, or a LIMIT above 100 (`FETCH FIRST n ROWS ONLY` counts; an aggregate with no GROUP BY needs no LIMIT, since it returns one row)
15. has an estimated cost above 10,000, according to PostgreSQL's `EXPLAIN` (the one rule that asks the database, before running anything)

Every reason is reported at once. When a query is blocked, the agent sends the reasons back to the model and lets it try again, up to three times. Allowed queries run in a read-only transaction with a 5 second timeout, so PostgreSQL refuses a write even if the guardrail misses one.

## Files

- `guardrail.py`: the checks. `check(sql)` returns a list of reasons, empty if the query is allowed.
- `agent.py`: asks the model for SQL, checks it, runs it.
- `app.py`: a FastAPI server with three API routes (`/api/ask`, `/api/check`, `/api/info`) plus `/` for the page.
- `index.html`: the web page. Plain HTML, CSS and JavaScript in one file, no build step.
- `schema.sql`: a small demo database (departments, students, courses, enrollments, user_accounts). Rerun it after updating: it now adds a `phone` column to students.
- `test_guardrail.py`: 79 tests. They need no database and no model.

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

- Restricted columns only cover the ones listed in `RESTRICTED_COLUMNS`. A sensitive column nobody listed is readable.
- `JOIN ... ON TRUE` passes the join rule. The cost rule and the timeout are what stop it.
- The cost rule trusts PostgreSQL's estimate. On a table that has never been analysed, or with a LIMIT that lets the planner expect to stop early, the estimate can be far off.
- sqlglot and PostgreSQL are different parsers. If they ever read a query differently, the guardrail checks one meaning and the database runs another. The code runs the original string, not SQL regenerated from the checked tree.
- A query the guardrail cannot resolve (an unknown column, or SQL sqlglot does not fully understand) is blocked. That is safe, but it can block a valid query.
- In production, also connect as a database user that only has SELECT on the four allowed tables. Database permissions cannot be talked around.
