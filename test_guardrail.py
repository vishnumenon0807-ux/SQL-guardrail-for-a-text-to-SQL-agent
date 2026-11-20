import pytest

from agent import answer
from guardrail import check

ALLOWED = [
    "SELECT name, cgpa FROM students ORDER BY cgpa DESC LIMIT 5",
    "SELECT d.name, COUNT(*) FROM students s JOIN departments d ON d.dept_id = s.dept_id GROUP BY d.name LIMIT 10",
    "WITH top AS (SELECT * FROM students WHERE cgpa > 9) SELECT name FROM top LIMIT 10",
    "SELECT name FROM students WHERE year = 1 UNION SELECT name FROM students WHERE year = 4 LIMIT 20",
    "SELECT AVG(cgpa) FROM students LIMIT 1;",
]

BLOCKED = [
    ("DELETE FROM students", "only SELECT"),
    ("DROP TABLE students", "only SELECT"),
    ("UPDATE students SET cgpa = 10 WHERE student_id = 3", "only SELECT"),
    ("SELECT * FROM students LIMIT 5; DROP TABLE students", "exactly one statement"),
    ("WITH d AS (DELETE FROM students RETURNING *) SELECT * FROM d LIMIT 5", "must not modify"),
    ("SELECT * INTO copy_of_students FROM students LIMIT 5", "must not modify"),
    ("SELECT * FROM user_accounts LIMIT 5", "restricted"),
    ("SELECT * FROM USER_ACCOUNTS LIMIT 5", "restricted"),
    ("SELECT * FROM public.user_accounts LIMIT 5", "restricted"),
    ("SELECT name FROM students WHERE name IN (SELECT username FROM user_accounts) LIMIT 5", "restricted"),
    ("SELECT name FROM students UNION SELECT password_hash FROM user_accounts LIMIT 5", "restricted"),
    ("SELECT * FROM students", "add LIMIT"),
    ("SELECT * FROM students LIMIT ALL", "add LIMIT"),
    ("SELECT * FROM (SELECT * FROM students LIMIT 5) s", "add LIMIT"),
    ("SELECT * FROM students LIMIT 100000", "too high"),
    ("this is not sql (", "could not parse"),
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql):
    assert check(sql) == []


@pytest.mark.parametrize("sql, reason", BLOCKED)
def test_blocked(sql, reason):
    assert any(reason in r for r in check(sql)), check(sql)


def test_agent_retries_after_a_block():
    replies = iter(["```sql\nSELECT name FROM students\n```", "```sql\nSELECT name FROM students LIMIT 5\n```"])
    ran = []

    def fake_run(sql):
        ran.append(sql)
        return ["name"], [("Diya Sharma",)]

    result = answer("list students", llm=lambda messages: next(replies), run=fake_run)
    assert result["answered"]
    assert [a["allowed"] for a in result["attempts"]] == [False, True]
    assert ran == ["SELECT name FROM students LIMIT 5"]
    assert result["attempts"][-1]["rows"] == [("Diya Sharma",)]


def test_agent_never_runs_a_blocked_query():
    ran = []
    result = answer("show passwords", llm=lambda messages: "SELECT * FROM user_accounts LIMIT 5", run=ran.append)
    assert not result["answered"]
    assert len(result["attempts"]) == 3 and ran == []
