"""Web UI for the guardrail. Run with: uvicorn app:app --reload

Open http://localhost:8000
"""

from pathlib import Path

import requests
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

import agent
from guardrail import MAX_LIMIT, RESTRICTED_COLUMNS, RESTRICTED_TABLES

app = FastAPI(title="SQL Guardrail")


class Question(BaseModel):
    question: str


class Query(BaseModel):
    sql: str


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/api/info")
def info():
    """What the page shows in its sidebar."""
    return {
        "schema": agent.SCHEMA,
        "restricted_tables": sorted(RESTRICTED_TABLES),
        "restricted_columns": sorted(f"{t}.{c}" for t, cols in RESTRICTED_COLUMNS.items() for c in cols),
        "max_limit": MAX_LIMIT,
        "max_attempts": agent.MAX_ATTEMPTS,
        "model": agent.LLM_MODEL,
    }


@app.post("/api/ask")
def ask(body: Question):
    """A question in English. The model writes the SQL."""
    try:
        return agent.answer(body.question)
    except requests.RequestException as err:
        return {"attempts": [], "answered": False, "error": f"Could not reach the model at {agent.LLM_BASE_URL}: {err}"}


@app.post("/api/check")
def check_sql(body: Query):
    """SQL typed by hand. Useful for trying attacks without a model."""
    attempt = agent.check_and_run(body.sql)
    return {"attempts": [attempt], "answered": attempt["allowed"]}
