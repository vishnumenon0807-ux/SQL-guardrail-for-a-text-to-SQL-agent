"""Checks a SQL query before it is allowed to run.

check(sql) returns a list of reasons the query is blocked.
An empty list means the query is allowed.

One more rule needs the database: check_cost() looks at PostgreSQL's
estimated cost, and agent.run_query() calls it before running anything.
"""

import logging

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

logging.getLogger("sqlglot").setLevel(logging.ERROR)

# The tables a query may use, with their columns. Anything not listed is
# blocked, so a system table like pg_shadow is blocked without being named.
SCHEMA = {
    "departments": {"dept_id": "int", "name": "text"},
    "students": {"student_id": "int", "name": "text", "dept_id": "int", "year": "int",
                 "cgpa": "numeric", "phone": "text"},
    "courses": {"course_id": "int", "code": "text", "title": "text", "credits": "int", "dept_id": "int"},
    "enrollments": {"student_id": "int", "course_id": "int", "semester": "text", "grade": "text"},
}

# Named here only so the block message can say "restricted". The allowlist
# above already blocks them.
RESTRICTED_TABLES = {"user_accounts"}

# Columns no query may read, even inside an allowed table.
RESTRICTED_COLUMNS = {"students": {"phone"}}

MAX_LIMIT = 100
MAX_QUERY_CHARS = 2000
MAX_TABLES = 4        # table references per query, counting self-joins
MAX_DEPTH = 3         # a SELECT inside a SELECT inside a SELECT, and no deeper
MAX_COST = 10_000     # PostgreSQL's estimated cost units, see check_cost()

# Functions a query may call. Anything else is blocked: pg_sleep, query_to_xml,
# lo_import, pg_read_file, dblink, set_config, version(), and any function
# PostgreSQL adds later. These are sqlglot's names, which differ from
# PostgreSQL's in a few places, noted on the right.
ALLOWED_FUNCTIONS = {
    # aggregates
    "count", "avg", "sum", "min", "max", "stddev", "variance",
    "group_concat",                                  # string_agg
    "percentile_cont", "mode",
    # window functions
    "row_number", "rank", "dense_rank", "ntile", "lag", "lead",
    # numbers
    "round", "abs", "ceil", "floor", "sign", "sqrt", "power", "greatest", "least",
    # text
    "lower", "upper", "length", "trim", "concat", "concat_ws", "substring",
    "replace", "split_part", "initcap", "left", "right", "reverse",
    "str_position",                                  # position, strpos
    "regexp_like", "regexp_i_like",                  # the ~ and ~* operators
    # dates
    "current_date", "current_timestamp", "extract", "date", "age",
    "timestamp_trunc",                               # date_trunc
    "time_to_str",                                   # to_char
    # other
    "coalesce", "nullif", "cast", "case", "if", "exists",
    "rand",                                          # random(), but see ORDER BY rule
}

# Anything that writes. These can hide inside a SELECT, for example
# WITH d AS (DELETE FROM students RETURNING *) SELECT * FROM d
WRITE_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
    exp.Alter, exp.TruncateTable, exp.Copy, exp.Command, exp.Into,
)


def check(sql: str) -> list[str]:
    if len(sql) > MAX_QUERY_CHARS:
        return [f"the query is longer than {MAX_QUERY_CHARS} characters"]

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

    if tree.find(exp.Lock):
        reasons.append("FOR UPDATE and FOR SHARE are not allowed, they lock rows")

    reasons += check_functions(tree)

    if any(order.find(exp.Rand) for order in tree.find_all(exp.Order)):
        reasons.append("ORDER BY random() is not allowed, it sorts the whole table")

    table_reasons = check_tables(tree)
    reasons += table_reasons
    reasons += check_joins(tree)

    if query_depth(tree) > MAX_DEPTH:
        reasons.append(f"subqueries are nested more than {MAX_DEPTH} levels deep")

    # Columns can only be resolved once every table is known and allowed.
    if not table_reasons:
        reasons += check_columns(tree)

    reasons += check_limit(tree)
    return reasons


def check_functions(tree: exp.Expression) -> list[str]:
    reasons = []
    for func in tree.find_all(exp.Func):
        if isinstance(func, exp.Connector):
            continue  # sqlglot counts AND, OR and XOR as functions; they are just logic
        # Functions sqlglot does not know come back as Anonymous, with the
        # name as typed. Known ones have their own class and name.
        name = func.name.lower() if isinstance(func, exp.Anonymous) else func.sql_name().lower()
        if name not in ALLOWED_FUNCTIONS:
            reasons.append(f"function {name}() is not allowed")
    return list(dict.fromkeys(reasons))  # drop repeats, keep order


def check_tables(tree: exp.Expression) -> list[str]:
    reasons = []
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    count = 0

    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            continue  # a function in FROM, which check_functions handles
        name = table.name.lower()
        schema_name = table.db.lower()
        if not schema_name and name in cte_names:
            continue  # a name the query defined itself in WITH

        count += 1
        if table.catalog or schema_name not in ("", "public"):
            reasons.append(f"table '{table.sql(dialect='postgres')}' is outside the public schema")
        elif name in RESTRICTED_TABLES:
            reasons.append(f"table '{table.name}' is restricted")
        elif name not in SCHEMA:
            reasons.append(f"table '{table.name}' is not one of the allowed tables")

    if count > MAX_TABLES:
        reasons.append(f"the query uses {count} tables, the maximum is {MAX_TABLES}")
    return reasons


def check_joins(tree: exp.Expression) -> list[str]:
    for join in tree.find_all(exp.Join):
        is_cross = (join.args.get("kind") or "").upper() == "CROSS"
        has_condition = join.args.get("on") is not None or join.args.get("using")
        if is_cross or not has_condition:
            # Covers CROSS JOIN, NATURAL JOIN and comma joins (FROM a, b).
            return ["write every join as JOIN ... ON ..., with no CROSS JOIN or comma between tables"]
    return []


def query_depth(tree: exp.Expression) -> int:
    """How deeply SELECTs are nested. A plain query is 1."""
    deepest = 0
    for select in tree.find_all(exp.Select):
        depth, node = 1, select.parent
        while node is not None:
            if isinstance(node, exp.Select):
                depth += 1
            node = node.parent
        deepest = max(deepest, depth)
    return deepest


def check_columns(tree: exp.Expression) -> list[str]:
    """Resolve every column to its table, then check the restricted list.

    qualify() expands SELECT * into the real columns and attaches a table to
    each one, so students.phone is found whether it is selected, filtered
    on, sorted by, renamed, or pulled in by a star inside a subquery.
    """
    try:
        resolved = qualify(tree.copy(), schema=SCHEMA, dialect="postgres")
        scopes = list(traverse_scope(resolved))
    except SqlglotError as err:
        message = str(err).split(". Line")[0]
        return [f"could not resolve the columns: {message}"]

    if resolved.find(exp.TableColumn):
        # SELECT s FROM students s returns the whole row, phone included.
        return ["a whole row like 's' or 'students' cannot be selected, list the columns"]

    star = any(not isinstance(s.parent, exp.Count) for s in tree.find_all(exp.Star))
    hint = " (SELECT * includes it, list the columns you need)" if star else ""

    reasons = []
    for scope in scopes:
        for column in scope.columns:
            source = scope.sources.get(column.table)
            if not isinstance(source, exp.Table):
                continue
            table, name = source.name.lower(), column.name.lower()
            if name in RESTRICTED_COLUMNS.get(table, ()):
                reasons.append(f"column '{table}.{name}' is restricted{hint}")
    return list(dict.fromkeys(reasons))


def returns_one_row(tree: exp.Expression) -> bool:
    """True for a query like SELECT COUNT(*) FROM students.

    Aggregates with no GROUP BY always return exactly one row, so they do
    not need a LIMIT.
    """
    if not isinstance(tree, exp.Select) or tree.args.get("group"):
        return False
    columns = tree.expressions
    return bool(columns) and all(
        c.find(exp.AggFunc) and not c.find(exp.Window) for c in columns
    )


def check_limit(tree: exp.Expression) -> list[str]:
    limit = tree.args.get("limit")
    if limit is None and returns_one_row(tree):
        return []

    if isinstance(limit, exp.Limit):
        count = limit.expression
    elif isinstance(limit, exp.Fetch):
        # FETCH FIRST 5 ROWS ONLY is PostgreSQL's standard spelling of LIMIT 5.
        # PERCENT and WITH TIES can return more than n rows, so they don't count.
        options = limit.args.get("limit_options")
        odd = options is not None and (options.args.get("percent") or options.args.get("with_ties"))
        count = None if odd else limit.args.get("count")
    else:
        count = None

    if not (isinstance(count, exp.Literal) and count.name.isdigit()):
        return [f"add LIMIT n at the end, with n at most {MAX_LIMIT}"]
    if int(count.name) > MAX_LIMIT:
        return [f"LIMIT {count.name} is too high, the maximum is {MAX_LIMIT}"]
    return []


def check_cost(estimated_cost: float) -> list[str]:
    """The one rule that needs the database.

    agent.run_query() asks PostgreSQL for its plan with EXPLAIN (which does
    not run the query) and passes the estimated total cost here.
    """
    if estimated_cost > MAX_COST:
        return [f"the estimated cost is {estimated_cost:,.0f}, the maximum is {MAX_COST:,}"]
    return []


def visible_schema() -> dict[str, list[str]]:
    """The tables and columns the model is shown, restricted columns left out."""
    return {
        table: [c for c in columns if c not in RESTRICTED_COLUMNS.get(table, ())]
        for table, columns in SCHEMA.items()
    }


if __name__ == "__main__":
    import sys

    problems = check(sys.argv[1])
    print("ALLOWED" if not problems else "BLOCKED: " + "; ".join(problems))
