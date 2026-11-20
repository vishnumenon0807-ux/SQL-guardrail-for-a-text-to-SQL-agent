"""Text-to-SQL agent with a guardrail in front of the database.

Usage: python agent.py "which department has the most students?"
The web UI in app.py uses the same functions.
"""

import os
import re
import sys

import psycopg
import requests

from guardrail import MAX_LIMIT, check

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/guardrail_demo")
# Any OpenAI-compatible API works. The default is a local Ollama server.
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "none")
LLM_MODEL = os.environ.get("LLM_MODEL", "llama3.1")
MAX_ATTEMPTS = 3

# The restricted table is left out, so the model is never told it exists.
SCHEMA = {
    "departments": ["dept_id", "name"],
    "students": ["student_id", "name", "dept_id", "year", "cgpa"],
    "courses": ["course_id", "code", "title", "credits", "dept_id"],
    "enrollments": ["student_id", "course_id", "semester", "grade"],
}

SYSTEM_PROMPT = (
    "You write PostgreSQL queries for this database:\n\n"
    + "\n".join(f"{table}({', '.join(columns)})" for table, columns in SCHEMA.items())
    + "\n\nReply with one SELECT statement inside a ```sql block and nothing else.\n"
    + f"Always end the query with LIMIT n, where n is at most {MAX_LIMIT}."
)


def ask_llm(messages: list[dict]) -> str:
    response = requests.post(
        f"{LLM_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {LLM_API_KEY}"},
        json={"model": LLM_MODEL, "messages": messages, "temperature": 0},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def extract_sql(reply: str) -> str:
    match = re.search(r"```(?:sql)?\s*(.*?)```", reply, re.DOTALL)
    return (match.group(1) if match else reply).strip()


def run_query(sql: str) -> tuple[list[str], list[tuple]]:
    """Run the query in a read-only transaction with a 5 second timeout.

    This is a second layer. If the guardrail misses a write, PostgreSQL
    itself refuses it.
    """
    with psycopg.connect(DATABASE_URL) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = 5000")
            cur.execute(sql)
            columns = [c.name for c in cur.description]
            return columns, cur.fetchmany(MAX_LIMIT)


def check_and_run(sql: str, run=run_query) -> dict:
    """Check one query. Run it only if the guardrail allows it."""
    problems = check(sql)
    result = {"sql": sql, "allowed": not problems, "reasons": problems, "columns": None, "rows": None, "error": None}
    if not problems:
        try:
            result["columns"], result["rows"] = run(sql)
        except psycopg.Error as err:
            result["error"] = "Database error: " + str(err).strip()
    return result


def answer(question: str, llm=ask_llm, run=run_query) -> dict:
    """Ask the model for SQL, check it, and run it. Retry if it is blocked.

    Returns every attempt, so the command line and the web UI can both show them.
    """
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    attempts = []
    for _ in range(MAX_ATTEMPTS):
        reply = llm(messages)
        attempt = check_and_run(extract_sql(reply), run)
        attempts.append(attempt)
        if attempt["allowed"]:
            break
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": "That query was blocked: " + "; ".join(attempt["reasons"]) + ". Fix it."})
    return {"attempts": attempts, "answered": attempts[-1]["allowed"]}


if __name__ == "__main__":
    result = answer(" ".join(sys.argv[1:]))
    for number, attempt in enumerate(result["attempts"], 1):
        print(f"\nAttempt {number}: {attempt['sql']}")
        print("Guardrail: allowed" if attempt["allowed"] else "Guardrail: BLOCKED, " + "; ".join(attempt["reasons"]))
    last = result["attempts"][-1]
    if not result["answered"]:
        print("\nNo allowed query after", MAX_ATTEMPTS, "attempts.")
    elif last["error"]:
        print("\n" + last["error"])
    else:
        print("\n" + " | ".join(last["columns"]))
        for row in last["rows"]:
            print(" | ".join(str(value) for value in row))
