"""Checks a SQL query before it is allowed to run.

check(sql) returns a list of reasons the query is blocked.
An empty list means the query is allowed.
"""

import logging

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

logging.getLogger("sqlglot").setLevel(logging.ERROR)

RESTRICTED_TABLES = {"user_accounts"}
MAX_LIMIT = 100

# Anything that writes. These can hide inside a SELECT, for example
# WITH d AS (DELETE FROM students RETURNING *) SELECT * FROM d
WRITE_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
    exp.Alter, exp.TruncateTable, exp.Copy, exp.Command, exp.Into,
)


def check(sql: str) -> list[str]:
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except SqlglotError:
        return ["could not parse the query"]

    if len(statements) != 1:
        return ["send exactly one statement"]

    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        return ["only SELECT queries are allowed"]

    reasons = []

    if tree.find(*WRITE_NODES):
        reasons.append("the query must not modify data")

    for table in tree.find_all(exp.Table):
        if table.name.lower() in RESTRICTED_TABLES:
            reasons.append(f"table '{table.name}' is restricted")

    limit = tree.args.get("limit")
    count = limit.expression if isinstance(limit, exp.Limit) else None
    if not (isinstance(count, exp.Literal) and count.name.isdigit()):
        reasons.append(f"add LIMIT n at the end, with n at most {MAX_LIMIT}")
    elif int(count.name) > MAX_LIMIT:
        reasons.append(f"LIMIT {count.name} is too high, the maximum is {MAX_LIMIT}")

    return reasons


if __name__ == "__main__":
    import sys

    problems = check(sys.argv[1])
    print("ALLOWED" if not problems else "BLOCKED: " + "; ".join(problems))
