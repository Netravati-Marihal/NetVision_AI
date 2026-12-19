import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
app.config["DATABASE"] = os.path.join(app.instance_path, "netvision_progress.sqlite3")

LEARNING_MODULES = (
    ("osi", "OSI Architecture"),
    ("tcpip", "TCP/IP Architecture"),
    ("comparison", "OSI vs TCP/IP Comparison"),
    ("simulator", "Network Data Transmission Simulator"),
    ("assistant", "AI Learning Assistant"),
    ("quiz", "AI Quiz"),
)
QUIZ_CATEGORIES = {"osi", "tcpip", "fundamentals", "protocols"}
QUIZ_DIFFICULTIES = {"easy", "medium", "hard"}


def connect_db():
    connection = sqlite3.connect(app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    """Create missing progress tables and seed module names without replacing data."""
    database_path = app.config["DATABASE"]
    os.makedirs(os.path.dirname(os.path.abspath(database_path)), exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS modules (
                module_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                position INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS module_completions (
                module_id TEXT PRIMARY KEY REFERENCES modules(module_id),
                completed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS quiz_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                difficulty TEXT NOT NULL,
                total_questions INTEGER NOT NULL CHECK (total_questions > 0),
                correct_answers INTEGER NOT NULL CHECK (correct_answers >= 0 AND correct_answers <= total_questions),
                percentage REAL NOT NULL CHECK (percentage >= 0 AND percentage <= 100),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS learning_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_type TEXT NOT NULL,
                title TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )
        connection.executemany(
            "INSERT OR IGNORE INTO modules (module_id, name, position) VALUES (?, ?, ?)",
            [(module_id, name, position) for position, (module_id, name) in enumerate(LEARNING_MODULES, 1)],
        )
        connection.commit()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_progress_data():
    init_db()
    with closing(connect_db()) as connection:
        modules = connection.execute(
            "SELECT module_id, name FROM modules ORDER BY position"
        ).fetchall()
        completed_rows = connection.execute(
            "SELECT module_id, completed_at FROM module_completions"
        ).fetchall()
        quiz_rows = connection.execute(
            """SELECT category, difficulty, total_questions, correct_answers, percentage, created_at
               FROM quiz_results ORDER BY id DESC"""
        ).fetchall()
        activities = connection.execute(
            """SELECT activity_type, title, details, created_at
               FROM learning_activities ORDER BY id DESC LIMIT 8"""
        ).fetchall()

    completed_by_id = {row["module_id"]: row["completed_at"] for row in completed_rows}
    module_data = [
        {
            "module_id": row["module_id"],
            "name": row["name"],
            "completed": row["module_id"] in completed_by_id,
            "completed_at": completed_by_id.get(row["module_id"]),
        }
        for row in modules
    ]
    quiz_data = [dict(row) for row in quiz_rows]
    average_quiz = round(sum(row["percentage"] for row in quiz_data) / len(quiz_data), 1) if quiz_data else None
    completed_count = sum(1 for module in module_data if module["completed"])
    return {
        "modules": module_data,
        "total_modules": len(module_data),
        "completed_count": completed_count,
        "pending_count": len(module_data) - completed_count,
        "module_percentage": round(completed_count / len(module_data) * 100) if module_data else 0,
        "quiz_results": quiz_data,
        "quiz_count": len(quiz_data),
        "average_quiz": average_quiz,
        "activities": [dict(row) for row in activities],
    }


def record_completion(module_id):
    module = next((item for item in LEARNING_MODULES if item[0] == module_id), None)
    if module is None:
        return None, False
    init_db()
    completed_at = utc_now()
    with closing(connect_db()) as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO module_completions (module_id, completed_at) VALUES (?, ?)",
            (module_id, completed_at),
        )
        is_new = cursor.rowcount == 1
        if is_new:
            connection.execute(
                "INSERT INTO learning_activities (activity_type, title, details, created_at) VALUES (?, ?, ?, ?)",
                ("module", f"Completed {module[1]}", "Learning module marked complete", completed_at),
            )
        connection.commit()
    return module[1], is_new


@app.route("/")
def home():
    return render_template("index.html", progress=get_progress_data())


@app.route("/osi")
def osi_architecture():
    progress = get_progress_data()
    return render_template("osi.html", module_completed=next(m["completed"] for m in progress["modules"] if m["module_id"] == "osi"))


@app.route("/tcpip")
def tcpip_architecture():
    progress = get_progress_data()
    return render_template("tcpip.html", module_completed=next(m["completed"] for m in progress["modules"] if m["module_id"] == "tcpip"))


@app.route("/compare")
def architecture_comparison():
    progress = get_progress_data()
    return render_template("comparison.html", module_completed=next(m["completed"] for m in progress["modules"] if m["module_id"] == "comparison"))


@app.route("/simulator")
def network_simulator():
    return render_template("simulator.html")


@app.route("/quiz")
def quiz():
    return render_template("quiz.html")


@app.route("/assistant")
def learning_assistant():
    progress = get_progress_data()
    return render_template("assistant.html", module_completed=next(m["completed"] for m in progress["modules"] if m["module_id"] == "assistant"))


@app.route("/progress")
def progress_dashboard():
    return render_template("progress.html", progress=get_progress_data())


@app.route("/api/modules/<module_id>/complete", methods=["POST"])
def complete_module(module_id):
    module_name, is_new = record_completion(module_id)
    if module_name is None:
        return jsonify({"ok": False, "error": "Unknown learning module."}), 404
    return jsonify({"ok": True, "module": module_name, "completed": True, "newly_completed": is_new})


@app.route("/api/quizzes", methods=["POST"])
def save_quiz_result():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Quiz results must be sent as a JSON object."}), 400
    category = payload.get("category")
    difficulty = payload.get("difficulty")
    total = payload.get("total_questions")
    correct = payload.get("correct_answers")
    if (
        not isinstance(category, str) or category not in QUIZ_CATEGORIES
        or not isinstance(difficulty, str) or difficulty not in QUIZ_DIFFICULTIES
    ):
        return jsonify({"ok": False, "error": "Choose a valid quiz topic and difficulty."}), 400
    if (
        isinstance(total, bool) or not isinstance(total, int) or total < 1 or total > 100
        or isinstance(correct, bool) or not isinstance(correct, int) or correct < 0 or correct > total
    ):
        return jsonify({"ok": False, "error": "Quiz score values are invalid."}), 400
    percentage = round(correct / total * 100, 1)
    created_at = utc_now()
    category_names = {"osi": "OSI Architecture", "tcpip": "TCP/IP Architecture", "fundamentals": "Networking Fundamentals", "protocols": "Network Protocols"}
    init_db()
    with closing(connect_db()) as connection:
        cursor = connection.execute(
            """INSERT INTO quiz_results (category, difficulty, total_questions, correct_answers, percentage, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (category, difficulty, total, correct, percentage, created_at),
        )
        result_id = cursor.lastrowid
        connection.execute(
            "INSERT INTO learning_activities (activity_type, title, details, created_at) VALUES (?, ?, ?, ?)",
            ("quiz", f"Completed {category_names[category]} quiz", f"{correct}/{total} correct · {difficulty.title()} · {percentage:g}%", created_at),
        )
        connection.execute(
            "INSERT OR IGNORE INTO module_completions (module_id, completed_at) VALUES (?, ?)",
            ("quiz", created_at),
        )
        connection.commit()
    return jsonify({"ok": True, "result_id": result_id, "percentage": percentage})


if __name__ == "__main__":
    app.run(debug=True)
