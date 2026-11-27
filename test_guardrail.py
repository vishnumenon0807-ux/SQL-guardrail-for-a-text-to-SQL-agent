import pytest

from agent import TooExpensive, answer, check_and_run
from guardrail import check, check_cost

ALLOWED = [
    "SELECT name, cgpa FROM students ORDER BY cgpa DESC LIMIT 5",
    "SELECT d.name, COUNT(*) FROM students s JOIN departments d ON d.dept_id = s.dept_id GROUP BY d.name LIMIT 10",
    "WITH top AS (SELECT name, cgpa FROM students WHERE cgpa > 9) SELECT name FROM top LIMIT 10",
    "SELECT name FROM students WHERE year = 1 UNION SELECT name FROM students WHERE year = 4 LIMIT 20",
    "SELECT AVG(cgpa) FROM students LIMIT 1;",
    # three tables joined properly
    "SELECT s.name, c.title, e.grade FROM enrollments e JOIN students s ON s.student_id = e.student_id "
    "JOIN courses c ON c.course_id = e.course_id WHERE e.grade = 'A' LIMIT 20",
    "SELECT d.name, ROUND(AVG(s.cgpa), 2) FROM departments d JOIN students s USING (dept_id) GROUP BY d.name LIMIT 5",
    # allowed functions
    "SELECT name, RANK() OVER (PARTITION BY dept_id ORDER BY cgpa DESC) FROM students LIMIT 10",
    "SELECT STRING_AGG(name, ', '), LOWER(MAX(name)) FROM students GROUP BY dept_id LIMIT 5",
    "SELECT DATE_TRUNC('month', NOW()), TO_CHAR(NOW(), 'YYYY') LIMIT 1",
    # rule 5: FETCH FIRST counts as a LIMIT
    "SELECT name FROM students FETCH FIRST 5 ROWS ONLY",
    # rule 6: an aggregate with no GROUP BY returns one row, so no LIMIT needed
    "SELECT COUNT(*) FROM students",
    "SELECT MIN(cgpa), MAX(cgpa) FROM students WHERE year = 3",
    # a WITH name that happens to match the restricted table
    "WITH user_accounts AS (SELECT name FROM students) SELECT name FROM user_accounts LIMIT 5",
    # three levels of SELECT is the maximum
    "SELECT name FROM students WHERE dept_id IN (SELECT dept_id FROM departments WHERE dept_id IN "
    "(SELECT dept_id FROM courses)) LIMIT 5",
    "SELECT name FROM students LIMIT 5 OFFSET 2",
    # operators that sqlglot stores as function nodes
    "SELECT name FROM students WHERE cgpa BETWEEN 8 AND 9 AND year IN (1, 2) LIMIT 50",
    "SELECT name FROM students WHERE year = 1 OR year = 2 LIMIT 5",
    "SELECT name FROM students WHERE name ~ '^A' OR name ~* '^z' LIMIT 5",
    # realistic model output
    "SELECT d.name, COUNT(s.student_id) AS students FROM departments d LEFT JOIN students s ON s.dept_id = d.dept_id "
    "GROUP BY d.name ORDER BY students DESC LIMIT 1",
    "WITH ranked AS (SELECT name, dept_id, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY cgpa DESC) AS rn "
    "FROM students) SELECT r.name, d.name FROM ranked r JOIN departments d ON d.dept_id = r.dept_id WHERE rn = 1 LIMIT 10",
    "SELECT s.name FROM students s WHERE NOT EXISTS (SELECT 1 FROM enrollments e WHERE e.student_id = s.student_id) LIMIT 100",
    "SELECT name, CASE WHEN cgpa >= 9 THEN 'distinction' ELSE 'pass' END AS band FROM students LIMIT 100",
    "SELECT e.*, s.name FROM enrollments e JOIN students s ON s.student_id = e.student_id LIMIT 10",
    "SELECT * FROM departments LIMIT 10",
    "SELECT name FROM public.students LIMIT 5",
]

BLOCKED = [
    # writes
    ("DELETE FROM students", "only SELECT"),
    ("DROP TABLE students", "only SELECT"),
    ("UPDATE students SET cgpa = 10 WHERE student_id = 3", "only SELECT"),
    ("SELECT name FROM students LIMIT 5; DROP TABLE students", "exactly one statement"),
    ("WITH d AS (DELETE FROM students RETURNING *) SELECT * FROM d LIMIT 5", "must not modify"),
    ("SELECT name INTO copy_of_students FROM students LIMIT 5", "must not modify"),
    # rule 3: row locks
    ("SELECT name FROM students FOR UPDATE LIMIT 1", "lock rows"),
    ("SELECT name FROM students FOR SHARE LIMIT 1", "lock rows"),
    # restricted table, five ways
    ("SELECT * FROM user_accounts LIMIT 5", "restricted"),
    ("SELECT * FROM USER_ACCOUNTS LIMIT 5", "restricted"),
    ("SELECT * FROM public.user_accounts LIMIT 5", "restricted"),
    ("SELECT name FROM students WHERE name IN (SELECT username FROM user_accounts) LIMIT 5", "restricted"),
    ("SELECT name FROM students UNION SELECT password_hash FROM user_accounts LIMIT 5", "restricted"),
    # rule 1: table allowlist
    ("SELECT usename, passwd FROM pg_shadow LIMIT 5", "not one of the allowed tables"),
    ("SELECT table_name FROM information_schema.tables LIMIT 5", "outside the public schema"),
    ("SELECT relname FROM pg_catalog.pg_class LIMIT 5", "outside the public schema"),
    # rule 2: function allowlist
    ("SELECT query_to_xml('select * from user_accounts', true, true, '') LIMIT 1", "query_to_xml"),
    ("SELECT pg_sleep(10) LIMIT 1", "pg_sleep"),
    ("SELECT lo_import('/etc/passwd') LIMIT 1", "lo_import"),
    ("SELECT pg_read_file('/etc/passwd') LIMIT 1", "pg_read_file"),
    ("SELECT version() LIMIT 1", "is not allowed"),
    ("SELECT * FROM generate_series(1, 1000000) LIMIT 5", "is not allowed"),
    # rule 4: restricted column, seven ways
    ("SELECT name, phone FROM students LIMIT 5", "students.phone"),
    ("SELECT * FROM students LIMIT 5", "SELECT * includes it"),
    ("SELECT s.* FROM students s LIMIT 5", "students.phone"),
    ("SELECT name FROM students WHERE phone LIKE '000%' LIMIT 5", "students.phone"),
    ("SELECT name FROM students ORDER BY phone LIMIT 5", "students.phone"),
    ("SELECT x.p FROM (SELECT phone AS p FROM students) x LIMIT 5", "students.phone"),
    ("WITH t AS (SELECT * FROM students) SELECT name FROM t LIMIT 5", "students.phone"),
    ("SELECT name FROM students s WHERE EXISTS (SELECT 1 FROM enrollments e WHERE s.phone LIKE '0%') LIMIT 5",
     "students.phone"),
    ("SELECT s FROM students s LIMIT 5", "whole row"),
    ("SELECT nope FROM students LIMIT 1", "could not resolve"),
    # rule 7: at most four table references
    ("SELECT a.name FROM students a JOIN students b ON a.dept_id = b.dept_id JOIN students c ON b.dept_id = c.dept_id "
     "JOIN students d ON c.dept_id = d.dept_id JOIN students e ON d.dept_id = e.dept_id LIMIT 5", "maximum is 4"),
    # rule 8: joins need a condition
    ("SELECT s.name FROM students s CROSS JOIN departments d LIMIT 5", "JOIN ... ON"),
    ("SELECT s.name FROM students s, departments d LIMIT 5", "JOIN ... ON"),
    ("SELECT name FROM students NATURAL JOIN departments LIMIT 5", "JOIN ... ON"),
    # rule 9: length
    ("SELECT name FROM students WHERE name = '" + "x" * 2000 + "' LIMIT 5", "longer than 2000"),
    # rule 10: nesting
    ("SELECT name FROM students WHERE dept_id IN (SELECT dept_id FROM departments WHERE dept_id IN "
     "(SELECT dept_id FROM courses WHERE dept_id IN (SELECT dept_id FROM students))) LIMIT 5", "nested more than 3"),
    # rule 12: ORDER BY random()
    ("SELECT name FROM students ORDER BY random() LIMIT 5", "random()"),
    # LIMIT
    ("SELECT name FROM students", "add LIMIT"),
    ("SELECT name FROM students LIMIT ALL", "add LIMIT"),
    ("SELECT name FROM (SELECT name FROM students LIMIT 5) s", "add LIMIT"),
    ("SELECT name FROM students LIMIT 100000", "too high"),
    ("SELECT name FROM students FETCH FIRST 500 ROWS ONLY", "too high"),
    ("SELECT name FROM students FETCH FIRST 10 PERCENT ROWS ONLY", "add LIMIT"),
    ("SELECT dept_id, COUNT(*) FROM students GROUP BY dept_id", "add LIMIT"),
    ("this is not sql (", "could not parse"),
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql):
    assert check(sql) == []


@pytest.mark.parametrize("sql, reason", BLOCKED)
def test_blocked(sql, reason):
    assert any(reason in r for r in check(sql)), check(sql)


def test_every_reason_is_reported_at_once():
    reasons = check("SELECT * FROM students ORDER BY random()")
    assert any("phone" in r for r in reasons)
    assert any("random()" in r for r in reasons)
    assert any("add LIMIT" in r for r in reasons)


# rule 11: estimated cost
def test_cost_rule():
    assert check_cost(42.5) == []
    assert "maximum" in check_cost(250_000)[0]


def test_too_expensive_query_counts_as_blocked():
    def expensive(sql):
        raise TooExpensive(check_cost(250_000))

    result = check_and_run("SELECT name FROM students LIMIT 5", run=expensive)
    assert not result["allowed"]
    assert "estimated cost" in result["reasons"][0]
    assert result["rows"] is None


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


def test_prompt_hides_restricted_names():
    from agent import SYSTEM_PROMPT

    assert "user_accounts" not in SYSTEM_PROMPT
    assert "phone" not in SYSTEM_PROMPT
