"""간단한 할 일 목록 웹 앱 (Flask + SQLite)."""

import calendar
import os
import sqlite3
from datetime import date, datetime, timedelta
from itertools import groupby

from flask import Flask, abort, g, make_response, redirect, render_template, request, url_for

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config["DATABASE"] = os.environ.get("TODO_DB", os.path.join(BASE_DIR, "todo.db"))

FILTERS = ("all", "active", "done")

# 목록 정렬 방식 (미완료 항목이 항상 먼저)
SORTS = {
    "due": ("마감일순", "due_date IS NULL, due_date, priority, id DESC"),
    "priority": ("우선순위순", "priority, due_date IS NULL, due_date, id DESC"),
}
DEFAULT_SORT = "due"
SORT_COOKIE = "todo_sort"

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
    "repeat_rule": "TEXT",                      # 매주 '0,2,4' / 매월 '15' / 매년 '3-15'
    "completed_at": "TEXT",                     # 완료 시각 'YYYY-MM-DD HH:MM:SS'
    "archived": "INTEGER NOT NULL DEFAULT 0",   # 1이면 목록에서 숨기고 내역에만 표시
}

HISTORY_PERIODS = {"7": "최근 7일", "30": "최근 30일", "all": "전체"}
WEEKDAYS = "월화수목금토일"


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
    """요청을 보낸 화면(목록 또는 완료 내역)으로 필터를 유지한 채 돌아간다."""
    if request.args.get("from") == "history":
        period = request.args.get("period", "7")
        return redirect(url_for("history", period=period if period in HISTORY_PERIODS else "7"))
    f = request.args.get("filter", "all")
    return redirect(url_for("index", filter=f if f in FILTERS else "all"))


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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

    rule = None
    if repeat == "weekly":
        days = sorted({int(v) for v in request.form.getlist("weekdays") if v in list("0123456")})
        rule = ",".join(map(str, days)) or None
    elif repeat == "monthly":
        rule = request.form.get("month_day", "").strip() or None
    elif repeat == "yearly":
        m, d = request.form.get("year_month", "").strip(), request.form.get("year_day", "").strip()
        rule = f"{m}-{d}" if m and d else None
    if rule is not None and parse_rule(repeat, rule) is None:
        rule = None  # 잘못된 값이면 마감일 기준으로

    if repeat != "none":
        # 비워두면 마감일(없으면 오늘) 기준으로 규칙을 정해 저장
        rule = rule_to_str(repeat, resolve_rule(repeat, rule, due_date))
        if due_date is None and repeat != "daily":
            # 마감일이 없으면 규칙에 맞는 가장 가까운 날(오늘 포함)로 설정
            first = next_occurrence(date.today() - timedelta(days=1), repeat, parse_rule(repeat, rule))
            due_date = first.isoformat()

    return title, priority, due_date, repeat, rule


# ---------------------------------------------------------- repeat helpers
# 반복 규칙
#   weekly : 요일 목록 (월=0 … 일=6)       저장 예: "0,2,4"
#   monthly: 날짜 1~31 (31 = 말일)          저장 예: "15"
#   yearly : (월, 일)                       저장 예: "3-15"
# 해당 날짜가 없는 달(예: 2월 30일)은 그 달의 말일로 맞춘다.

def clamp_date(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def parse_rule(repeat, rule):
    """저장된 규칙 문자열을 해석한다. 잘못됐거나 없으면 None."""
    if not rule:
        return None
    try:
        if repeat == "weekly":
            days = sorted({int(x) for x in rule.split(",")})
            return days if days and all(0 <= d <= 6 for d in days) else None
        if repeat == "monthly":
            day = int(rule)
            return day if 1 <= day <= 31 else None
        if repeat == "yearly":
            m, d = (int(x) for x in rule.split("-"))
            return (m, d) if 1 <= m <= 12 and 1 <= d <= calendar.monthrange(2024, m)[1] else None
    except ValueError:
        return None
    return None


def resolve_rule(repeat, rule, due_date):
    """규칙이 없으면 마감일(없으면 오늘)에서 만든다."""
    parsed = parse_rule(repeat, rule)
    if parsed is not None or repeat in ("none", "daily"):
        return parsed
    base = date.fromisoformat(due_date) if due_date else date.today()
    if repeat == "weekly":
        return [base.weekday()]
    if repeat == "monthly":
        return base.day
    return (base.month, base.day)


def rule_to_str(repeat, parsed):
    if parsed is None:
        return None
    if repeat == "weekly":
        return ",".join(map(str, parsed))
    if repeat == "monthly":
        return str(parsed)
    if repeat == "yearly":
        return f"{parsed[0]}-{parsed[1]}"
    return None


def next_occurrence(after, repeat, parsed):
    """after 다음날부터 규칙에 맞는 첫 날짜."""
    if repeat == "daily":
        return after + timedelta(days=1)
    if repeat == "weekly":
        for i in range(1, 8):
            d = after + timedelta(days=i)
            if d.weekday() in parsed:
                return d
    if repeat == "monthly":
        y, m = after.year, after.month
        while True:
            d = clamp_date(y, m, parsed)
            if d > after:
                return d
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if repeat == "yearly":
        y = after.year
        while True:
            d = clamp_date(y, *parsed)
            if d > after:
                return d
            y += 1
    raise ValueError(repeat)


def next_due(due_date, repeat, rule=None, today=None):
    """다음 마감일: 기존 마감일과 오늘 중 늦은 날 이후, 규칙에 맞는 첫 날."""
    today = today or date.today()
    base = date.fromisoformat(due_date) if due_date else today
    parsed = resolve_rule(repeat, rule, due_date)
    return next_occurrence(max(base, today), repeat, parsed).isoformat()


def repeat_label(todo):
    """'매주 월·수·금', '매월 15일', '매월 말일', '매년 3월 15일' 등."""
    repeat = todo["repeat"]
    parsed = resolve_rule(repeat, todo["repeat_rule"], todo["due_date"])
    if repeat == "weekly":
        return "매주 " + "·".join(WEEKDAYS[d] for d in parsed)
    if repeat == "monthly":
        return "매월 말일" if parsed == 31 else f"매월 {parsed}일"
    if repeat == "yearly":
        return f"매년 {parsed[0]}월 {parsed[1]}일"
    return REPEATS[repeat]


def rule_fields(todo=None):
    """수정 폼에 미리 채울 규칙 값."""
    fields = {"weekdays": [], "month_day": None, "year_month": None, "year_day": None}
    if todo is None or todo["repeat"] in ("none", "daily"):
        return fields
    parsed = resolve_rule(todo["repeat"], todo["repeat_rule"], todo["due_date"])
    if todo["repeat"] == "weekly":
        fields["weekdays"] = parsed
    elif todo["repeat"] == "monthly":
        fields["month_day"] = parsed
    else:
        fields["year_month"], fields["year_day"] = parsed
    return fields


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
    return {
        "PRIORITIES": PRIORITIES,
        "REPEATS": REPEATS,
        "WEEKDAYS": WEEKDAYS,
        "repeat_label": repeat_label,
        "rule_fields": rule_fields,
    }


# ------------------------------------------------------------------- routes
@app.get("/")
def index():
    current = request.args.get("filter", "all")
    if current not in FILTERS:
        current = "all"

    # 정렬: ?sort= 로 바꾸면 쿠키에 저장해 다음에도 유지
    sort_arg = request.args.get("sort")
    sort = sort_arg if sort_arg in SORTS else request.cookies.get(SORT_COOKIE)
    if sort not in SORTS:
        sort = DEFAULT_SORT

    query = "SELECT * FROM todos WHERE archived = 0"
    if current == "active":
        query += " AND done = 0"
    elif current == "done":
        query += " AND done = 1"
    query += " ORDER BY done, " + SORTS[sort][1]

    db = get_db()
    todos = db.execute(query).fetchall()
    total = db.execute("SELECT COUNT(*) FROM todos WHERE archived = 0").fetchone()[0]
    remaining = db.execute("SELECT COUNT(*) FROM todos WHERE done = 0").fetchone()[0]
    edit_id = request.args.get("edit", type=int)

    resp = make_response(render_template(
        "index.html",
        todos=todos,
        current=current,
        sort=sort,
        sorts={key: label for key, (label, _) in SORTS.items()},
        total=total,
        remaining=remaining,
        edit_id=edit_id,
    ))
    if sort_arg in SORTS:
        resp.set_cookie(SORT_COOKIE, sort, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return resp


@app.post("/add")
def add():
    title, priority, due_date, repeat, rule = read_form()
    if title:
        db = get_db()
        db.execute(
            "INSERT INTO todos (title, priority, due_date, repeat, repeat_rule)"
            " VALUES (?, ?, ?, ?, ?)",
            (title, priority, due_date, repeat, rule),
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
                "INSERT INTO todos (title, priority, due_date, repeat, repeat_rule)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    todo["title"],
                    todo["priority"],
                    next_due(todo["due_date"], todo["repeat"], todo["repeat_rule"]),
                    todo["repeat"],
                    todo["repeat_rule"],
                ),
            )
            next_id = cur.lastrowid
        db.execute(
            "UPDATE todos SET done = 1, next_id = ?, completed_at = ? WHERE id = ?",
            (next_id, now_str(), todo_id),
        )
    else:
        # 완료 취소: 그때 만들어진 다음 회차가 아직 미완료면 지운다 (중복 방지)
        if todo["next_id"]:
            db.execute("DELETE FROM todos WHERE id = ? AND done = 0", (todo["next_id"],))
        db.execute(
            "UPDATE todos SET done = 0, next_id = NULL, completed_at = NULL, archived = 0"
            " WHERE id = ?",
            (todo_id,),
        )

    db.commit()
    return back_to_list()


@app.post("/edit/<int:todo_id>")
def edit(todo_id):
    get_todo_or_404(todo_id)
    title, priority, due_date, repeat, rule = read_form()
    if title:
        db = get_db()
        db.execute(
            "UPDATE todos SET title = ?, priority = ?, due_date = ?, repeat = ?, repeat_rule = ?"
            " WHERE id = ?",
            (title, priority, due_date, repeat, rule, todo_id),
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
    """완료 항목을 목록에서 정리한다 (삭제하지 않고 완료 내역으로 보냄)."""
    db = get_db()
    db.execute("UPDATE todos SET archived = 1 WHERE done = 1")
    db.commit()
    return back_to_list()


# ------------------------------------------------------------- 완료 내역
def day_heading(day):
    """'YYYY-MM-DD' → '오늘 · 11월 30일 (월)' 같은 제목."""
    if day is None:
        return "완료 날짜 기록 없음"
    d = date.fromisoformat(day)
    label = f"{d.month}월 {d.day}일 ({WEEKDAYS[d.weekday()]})"
    if d.year != date.today().year:
        label = f"{d.year}년 " + label
    diff = (date.today() - d).days
    if diff == 0:
        return "오늘 · " + label
    if diff == 1:
        return "어제 · " + label
    return label


def days_late(todo):
    """마감일보다 며칠 늦게 완료했는지 (늦지 않았거나 알 수 없으면 0)."""
    if not todo["due_date"] or not todo["completed_at"]:
        return 0
    done_day = date.fromisoformat(todo["completed_at"][:10])
    return max(0, (done_day - date.fromisoformat(todo["due_date"])).days)


@app.get("/history")
def history():
    period = request.args.get("period", "7")
    if period not in HISTORY_PERIODS:
        period = "7"

    db = get_db()
    query = "SELECT * FROM todos WHERE done = 1"
    params = ()
    if period != "all":
        since = (date.today() - timedelta(days=int(period) - 1)).isoformat()
        query += " AND completed_at >= ?"
        params = (since,)
    query += " ORDER BY completed_at IS NULL, completed_at DESC, id DESC"
    rows = db.execute(query, params).fetchall()

    groups = [
        (day_heading(day), list(items))
        for day, items in groupby(rows, key=lambda r: r["completed_at"][:10] if r["completed_at"] else None)
    ]

    # 통계
    today = date.today()
    week_ago = (today - timedelta(days=6)).isoformat()
    count = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    with_due = db.execute(
        "SELECT due_date, completed_at FROM todos"
        " WHERE done = 1 AND due_date IS NOT NULL AND completed_at IS NOT NULL"
    ).fetchall()
    on_time = sum(1 for r in with_due if days_late(r) == 0)
    stats = {
        "today": count("SELECT COUNT(*) FROM todos WHERE done = 1 AND completed_at >= ?", today.isoformat()),
        "week": count("SELECT COUNT(*) FROM todos WHERE done = 1 AND completed_at >= ?", week_ago),
        "total": count("SELECT COUNT(*) FROM todos WHERE done = 1"),
        "on_time": round(on_time * 100 / len(with_due)) if with_due else None,
    }

    return render_template(
        "history.html",
        groups=groups,
        period=period,
        periods=HISTORY_PERIODS,
        stats=stats,
        days_late=days_late,
    )


@app.post("/history/clear")
def clear_history():
    """완료 내역 전체를 영구 삭제한다."""
    db = get_db()
    db.execute("DELETE FROM todos WHERE done = 1")
    db.commit()
    return back_to_list()


init_db()

if __name__ == "__main__":
    app.run(debug=True)
