"""Choose which breaks Cosmic Ray tries, and in what order. Runs inside the sandbox, with
Cosmic Ray's own Python, on the session file it planned: SESSION, WANTED (JSON), PER_LINE."""

import ast
import collections
import json
import sqlite3
import sys

wanted, per_line = json.loads(sys.argv[2]), int(sys.argv[3])
db = sqlite3.connect(sys.argv[1])
columns = [c[1] for c in db.execute("pragma table_info(mutation_specs)")]


def type_hints(path: str) -> list[tuple]:
    """Where type hints stand: changing one changes nothing a test could see."""
    found = []
    with open(path, encoding="utf-8") as source:
        tree = ast.parse(source.read())
    for node in ast.walk(tree):
        for hint in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            if isinstance(hint, ast.AST):
                start = (hint.lineno, hint.col_offset)
                found.append((start, (hint.end_lineno, hint.end_col_offset)))
    return found


hints = {path: type_hints(path) for path in wanted}
order = "module_path, start_pos_row, start_pos_col, operator_name, occurrence"
seen: collections.Counter = collections.Counter()
picked = []
for row in db.execute(f"select * from mutation_specs order by {order}").fetchall():
    spec = dict(zip(columns, row, strict=True))
    path = spec["module_path"].replace("\\", "/")
    at = (spec["start_pos_row"], spec["start_pos_col"])
    if at[0] not in wanted.get(path, ()) or any(a <= at < b for a, b in hints[path]):
        continue
    family = (path, at, spec["operator_name"].split("_")[0])
    picked.append((seen[family], (path, at[0]), spec["job_id"], row))
    seen[family] += 1

picked.sort(key=lambda p: p[0])  # one of each sort on every line before a second of any
on_line: collections.Counter = collections.Counter()
kept = []
for _, line, job, row in picked:
    if on_line[line] < per_line:
        on_line[line] += 1
        kept.append((job, row))

db.execute("delete from mutation_specs")
db.execute("delete from work_items")
db.executemany("insert into work_items (job_id) values (?)", [(job,) for job, _ in kept])
marks = ",".join("?" * len(columns))
db.executemany(f"insert into mutation_specs values ({marks})", [row for _, row in kept])
db.commit()
