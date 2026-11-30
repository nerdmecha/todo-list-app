"""간단한 할 일 목록 웹 앱 (Flask + SQLite)."""

import calendar
import os
import sqlite3
from datetime import date, timedelta

from flask import Flask, abort, g, redirect, render_template, request, url_for

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config["DATABASE"] = os.environ.get("TODO_DB", os.path.join(BASE_DIR, "todo.db"))

FILTERS = ("all", "active", "done")

# 우선순위: 숫자가 작을수록 높음 (정렬에 그대로 사용)
PRIORITIES = {1: "높음", 2: "보통", 3: "낮음"}
DEFAULT_PRIORITY = 2

REPEATS = {
    "none": "반복 안 함",
    "daily": "매일",
    "weekly": "매주",
    "monthly": "매월",
    "yearly": "매년",
}


# ---------------------------------------------------------------- DB helpers
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# 기존 DB에 없으면 추가할 컬럼들 (간단한 마이그레이션)
EXTRA_COLUMNS = {
    "priority": f"INTEGER NOT NULL DEFAULT {DEFAULT_PRIORITY}",
    "due_date": "TEXT",                         # YYYY-MM-DD 또는 NULL
    "repeat": "TEXT NOT NULL DEFAULT 'none'",
    "next_id": "INTEGER",                       # 반복 완료 시 생성된 다음 항목 id
}


def init_db():
    with app.app_context():
        db = get_db()
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS todos (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT    NOT NULL,
                done       INTEGER NOT NULL DEFAULT 0,
                created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
            )
            """
        )
        existing = {row["name"] for row in db.execute("PRAGMA table_info(todos)")}
        for name, ddl in EXTRA_COLUMNS.items():
            if name not in existing:
                db.execute(f"ALTER TABLE todos ADD COLUMN {name} {ddl}")
        db.commit()


def get_todo_or_404(todo_id):
    todo = get_db().execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
    if todo is None:
        abort(404)
    return todo


def back_to_list():
    """현재 필터를 유지한 채 목록으로 돌아간다."""
    f = request.args.get("filter", "all")
    return redirect(url_for("index", filter=f if f in FILTERS else "all"))


# ------------------------------------------------------------ form parsing
def read_form():
    """폼에서 제목/우선순위/마감일/반복 값을 읽고 검증한다."""
    title = request.form.get("title", "").strip()[:200]

    priority = request.form.get("priority", type=int)
    if priority not in PRIORITIES:
        priority = DEFAULT_PRIORITY

    due_date = None
    raw_due = request.form.get("due_date", "").strip()
    if raw_due:
        try:
            due_date = date.fromisoformat(raw_due).isoformat()
        except ValueError:
            pass

    repeat = request.form.get("repeat", "none")
    if repeat not in REPEATS:
        repeat = "none"

    return title, priority, due_date, repeat


# ---------------------------------------------------------- repeat helpers
def add_months(d, months):
    month_index = d.month - 1 + months
    year, month = d.year + month_index // 12, month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def advance(d, repeat):
    if repeat == "daily":
        return d + timedelta(days=1)
    if repeat == "weekly":
        return d + timedelta(weeks=1)
    if repeat == "monthly":
        return add_months(d, 1)
    if repeat == "yearly":
        return add_months(d, 12)
    raise ValueError(repeat)


def next_due(due_date, repeat, today=None):
    """다음 마감일: 기존 마감일 기준으로 한 주기씩 넘기되, 오늘 이후가 될 때까지."""
    today = today or date.today()
    base = date.fromisoformat(due_date) if due_date else today
    nxt = advance(base, repeat)
    while nxt <= today:
        nxt = advance(nxt, repeat)
    return nxt.isoformat()


# ------------------------------------------------------- template helpers
@app.template_filter("due_label")
def due_label(due_date):
    """마감일을 (표시 문구, css 클래스)로 바꾼다."""
    if not due_date:
        return None
    d = date.fromisoformat(due_date)
    diff = (d - date.today()).days
    if diff < 0:
        return f"{-diff}일 지남", "overdue"
    if diff == 0:
        return "오늘", "today"
    if diff == 1:
        return "내일", "soon"
    return f"D-{diff} ({d.month}/{d.day})", ""


@app.context_processor
def inject_choices():
    return {"PRIORITIES": PRIORITIES, "REPEATS": REPEATS}


# ------------------------------------------------------------------- routes
@app.get("/")
def index():
    current = request.args.get("filter", "all")
    if current not in FILTERS:
        current = "all"

    query = "SELECT * FROM todos"
    if current == "active":
        query += " WHERE done = 0"
    elif current == "done":
        query += " WHERE done = 1"
    # 미완료 먼저 → 마감일 빠른 순(없으면 뒤로) → 우선순위 높은 순 → 최신순
    query += " ORDER BY done, due_date IS NULL, due_date, priority, id DESC"

    db = get_db()
    todos = db.execute(query).fetchall()
    total = db.execute("SELECT COUNT(*) FROM todos").fetchone()[0]
    remaining = db.execute("SELECT COUNT(*) FROM todos WHERE done = 0").fetchone()[0]
    edit_id = request.args.get("edit", type=int)

    return render_template(
        "index.html",
        todos=todos,
        current=current,
        total=total,
        remaining=remaining,
        edit_id=edit_id,
    )


@app.post("/add")
def add():
    title, priority, due_date, repeat = read_form()
    if title:
        db = get_db()
        db.execute(
            "INSERT INTO todos (title, priority, due_date, repeat) VALUES (?, ?, ?, ?)",
            (title, priority, due_date, repeat),
        )
        db.commit()
    return back_to_list()


@app.post("/toggle/<int:todo_id>")
def toggle(todo_id):
    todo = get_todo_or_404(todo_id)
    db = get_db()

    if not todo["done"]:
        next_id = None
        if todo["repeat"] != "none":
            # 반복 항목을 완료하면 다음 회차를 새로 만든다
            cur = db.execute(
                "INSERT INTO todos (title, priority, due_date, repeat) VALUES (?, ?, ?, ?)",
                (
                    todo["title"],
                    todo["priority"],
                    next_due(todo["due_date"], todo["repeat"]),
                    todo["repeat"],
                ),
            )
            next_id = cur.lastrowid
        db.execute("UPDATE todos SET done = 1, next_id = ? WHERE id = ?", (next_id, todo_id))
    else:
        # 완료 취소: 그때 만들어진 다음 회차가 아직 미완료면 지운다 (중복 방지)
        if todo["next_id"]:
            db.execute("DELETE FROM todos WHERE id = ? AND done = 0", (todo["next_id"],))
        db.execute("UPDATE todos SET done = 0, next_id = NULL WHERE id = ?", (todo_id,))

    db.commit()
    return back_to_list()


@app.post("/edit/<int:todo_id>")
def edit(todo_id):
    get_todo_or_404(todo_id)
    title, priority, due_date, repeat = read_form()
    if title:
        db = get_db()
        db.execute(
            "UPDATE todos SET title = ?, priority = ?, due_date = ?, repeat = ? WHERE id = ?",
            (title, priority, due_date, repeat, todo_id),
        )
        db.commit()
    return back_to_list()


@app.post("/delete/<int:todo_id>")
def delete(todo_id):
    get_todo_or_404(todo_id)
    db = get_db()
    db.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
    db.commit()
    return back_to_list()


@app.post("/clear-done")
def clear_done():
    db = get_db()
    db.execute("DELETE FROM todos WHERE done = 1")
    db.commit()
    return back_to_list()


init_db()

if __name__ == "__main__":
    app.run(debug=True)
