
import os
import csv
import io
import sqlite3
from contextlib import contextmanager
from functools import wraps
from datetime import datetime
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, abort, make_response
)
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATABASE = os.path.join(BASE_DIR, "volunteerhub.db")

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "VOLUNTEERHUB_SECRET",
    "volunteerhub-local-demo-secret-change-before-deployment"
)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


# =========================================================
# DATABASE
# =========================================================

@contextmanager
def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def add_column(db, table, column, definition):
    columns = [
        row["name"]
        for row in db.execute(f"PRAGMA table_info({table})").fetchall()
    ]
    if column not in columns:
        db.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
        )


def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL DEFAULT 'employee',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS programs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Другое',
            description TEXT DEFAULT '',
            coordinator TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Активна',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            event_date TEXT NOT NULL,
            location TEXT DEFAULT '',
            description TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Открыта регистрация'
        );

        CREATE TABLE IF NOT EXISTS volunteers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            volunteer_id INTEGER NOT NULL
                REFERENCES volunteers(id) ON DELETE CASCADE,
            event_id INTEGER NOT NULL
                REFERENCES events(id) ON DELETE CASCADE,
            hours REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(volunteer_id, event_id)
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            icon TEXT DEFAULT '🏅',
            threshold_hours REAL NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS user_achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
            achievement_id INTEGER NOT NULL
                REFERENCES achievements(id) ON DELETE CASCADE,
            earned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, achievement_id)
        );
        """)

        # Расширение существующей базы без удаления старых данных
        add_column(db, "users", "department", "TEXT DEFAULT ''")
        add_column(db, "users", "position", "TEXT DEFAULT ''")

        add_column(db, "events", "program_id", "INTEGER REFERENCES programs(id)")
        add_column(db, "events", "category", "TEXT DEFAULT 'Другое'")
        add_column(db, "events", "capacity", "INTEGER DEFAULT 0")

        add_column(db, "applications", "status", "TEXT DEFAULT 'Подана'")
        add_column(db, "applications", "attendance_confirmed", "INTEGER DEFAULT 0")

        # Демо-аккаунты
        demo_users = [
            ("admin", "admin123", "Администратор системы",
             "admin@volunteerhub.local", "admin"),
            ("employee", "employee123", "Иванов Иван Иванович",
             "employee@volunteerhub.local", "employee")
        ]

        for username, password, name, email, role in demo_users:
            exists = db.execute(
                "SELECT id FROM users WHERE username=?",
                (username,)
            ).fetchone()

            if not exists:
                db.execute("""
                    INSERT INTO users
                    (username,password_hash,full_name,email,role)
                    VALUES(?,?,?,?,?)
                """, (
                    username,
                    generate_password_hash(password),
                    name,
                    email,
                    role
                ))

        # Программы
        default_programs = [
            (
                "Экологическая ответственность",
                "Экология",
                "Экологические акции, благоустройство территорий и забота об окружающей среде."
            ),
            (
                "Социальная помощь",
                "Благотворительность",
                "Поддержка детей, пожилых людей и социально уязвимых групп."
            ),
            (
                "Финансовая грамотность",
                "Образование",
                "Образовательные мероприятия по финансовой грамотности для школьников и студентов."
            ),
            (
                "Корпоративное наставничество",
                "Наставничество",
                "Передача профессионального опыта и развитие образовательных инициатив."
            )
        ]

        for title, category, description in default_programs:
            db.execute("""
                INSERT INTO programs(title,category,description)
                SELECT ?,?,?
                WHERE NOT EXISTS (
                    SELECT 1 FROM programs WHERE title=?
                )
            """, (title, category, description, title))

        # Достижения
        default_achievements = [
            ("Первый шаг", "Первое участие в волонтёрском мероприятии.", "🌱", 1),
            ("Активный волонтёр", "Набрано 5 волонтёрских часов.", "⭐", 5),
            ("Доброе сердце", "Набрано 10 волонтёрских часов.", "💙", 10),
            ("Герой команды", "Набрано 25 волонтёрских часов.", "🏆", 25),
            ("Лидер добрых дел", "Набрано 50 волонтёрских часов.", "👑", 50)
        ]

        for title, description, icon, threshold in default_achievements:
            db.execute("""
                INSERT INTO achievements(title,description,icon,threshold_hours)
                SELECT ?,?,?,?
                WHERE NOT EXISTS (
                    SELECT 1 FROM achievements WHERE title=?
                )
            """, (title, description, icon, threshold, title))

        # Демонстрационные мероприятия добавляются только при пустой таблице
        event_count = db.execute(
            "SELECT COUNT(*) FROM events"
        ).fetchone()[0]

        if event_count == 0:
            programs = db.execute(
                "SELECT id,title FROM programs"
            ).fetchall()

            program_ids = {row["title"]: row["id"] for row in programs}

            demo_events = [
                (
                    "Экологическая акция в городском парке",
                    "2026-12-15",
                    "Городской парк",
                    "Уборка территории и экологическое просвещение.",
                    "Открыта регистрация",
                    program_ids.get("Экологическая ответственность"),
                    "Экология",
                    30
                ),
                (
                    "Помощь детскому центру",
                    "2026-12-20",
                    "Детский центр",
                    "Проведение развивающих и творческих занятий.",
                    "Открыта регистрация",
                    program_ids.get("Социальная помощь"),
                    "Благотворительность",
                    20
                ),
                (
                    "Урок финансовой грамотности",
                    "2026-12-25",
                    "Образовательный центр",
                    "Обучение основам финансовой грамотности.",
                    "Планируется",
                    program_ids.get("Финансовая грамотность"),
                    "Образование",
                    15
                )
            ]

            db.executemany("""
                INSERT INTO events
                (title,event_date,location,description,status,
                 program_id,category,capacity)
                VALUES(?,?,?,?,?,?,?,?)
            """, demo_events)

        employee = db.execute(
            "SELECT full_name,email FROM users WHERE username='employee'"
        ).fetchone()

        if employee:
            db.execute("""
                INSERT OR IGNORE INTO volunteers(full_name,email)
                VALUES(?,?)
            """, (employee["full_name"], employee["email"]))


# =========================================================
# AUTHORIZATION AND COMMON FUNCTIONS
# =========================================================

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            flash("Для продолжения войдите в систему.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                return redirect(url_for("login"))

            if session.get("role") not in roles:
                abort(403)

            return view(*args, **kwargs)
        return wrapped
    return decorator


def current_email():
    if not session.get("user_id"):
        return None

    with get_db() as db:
        user = db.execute(
            "SELECT email FROM users WHERE id=?",
            (session["user_id"],)
        ).fetchone()

    return user["email"] if user else None


def create_notification(user_id, title, message):
    with get_db() as db:
        db.execute("""
            INSERT INTO notifications(user_id,title,message)
            VALUES(?,?,?)
        """, (user_id, title, message))


def update_achievements(user_id):
    with get_db() as db:
        user = db.execute(
            "SELECT email FROM users WHERE id=?",
            (user_id,)
        ).fetchone()

        if not user:
            return

        total_hours = db.execute("""
            SELECT COALESCE(SUM(a.hours),0)
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            WHERE v.email=?
        """, (user["email"],)).fetchone()[0]

        achievements = db.execute("""
            SELECT * FROM achievements
            WHERE threshold_hours <= ?
        """, (total_hours,)).fetchall()

        for achievement in achievements:
            db.execute("""
                INSERT OR IGNORE INTO user_achievements
                (user_id,achievement_id)
                VALUES(?,?)
            """, (user_id, achievement["id"]))


@app.context_processor
def inject_common_data():
    if not session.get("user_id"):
        return {
            "current_user": None,
            "current_role": None,
            "notification_count": 0
        }

    with get_db() as db:
        unread = db.execute("""
            SELECT COUNT(*) FROM notifications
            WHERE user_id=? AND is_read=0
        """, (session["user_id"],)).fetchone()[0]

    return {
        "current_user": session.get("full_name"),
        "current_role": session.get("role"),
        "notification_count": unread
    }


# =========================================================
# LOGIN AND LOGOUT
# =========================================================

@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db() as db:
            user = db.execute(
                "SELECT * FROM users WHERE username=?",
                (username,)
            ).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.update({
                "user_id": user["id"],
                "username": user["username"],
                "full_name": user["full_name"],
                "role": user["role"]
            })

            flash("Добро пожаловать в VolunteerHub!", "success")
            return redirect(url_for("index"))

        flash("Неверный логин или пароль.", "error")

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("Вы вышли из системы.", "success")
    return redirect(url_for("login"))


# =========================================================
# DASHBOARD
# =========================================================

@app.route("/")
@login_required

def index():
    email = current_email()

    with get_db() as db:
        events = db.execute("""
            SELECT e.*,
                (SELECT COUNT(*) FROM applications a
                 WHERE a.event_id=e.id) AS participants,
                (SELECT COUNT(*) FROM applications a
                 JOIN volunteers v ON v.id=a.volunteer_id
                 WHERE a.event_id=e.id AND v.email=?) AS joined
            FROM events e
            ORDER BY e.event_date
        """, (email,)).fetchall()

        volunteers = db.execute(
            "SELECT COUNT(*) FROM volunteers"
        ).fetchone()[0]

        applications = db.execute(
            "SELECT COUNT(*) FROM applications"
        ).fetchone()[0]

        hours = db.execute(
            "SELECT COALESCE(SUM(hours),0) FROM applications"
        ).fetchone()[0]

        open_events = db.execute("""
            SELECT e.*,
                (SELECT COUNT(*) FROM applications a
                 WHERE a.event_id=e.id) AS participants,
                (SELECT COUNT(*) FROM applications a
                 JOIN volunteers v ON v.id=a.volunteer_id
                 WHERE a.event_id=e.id AND v.email=?) AS joined
            FROM events e
            WHERE e.status='Открыта регистрация'
            ORDER BY e.event_date
        """, (email,)).fetchall()

        open_events_count = len(open_events)

        program_count = db.execute(
            "SELECT COUNT(*) FROM programs"
        ).fetchone()[0]

    return render_template(
        "index.html",
        events=events,
        volunteers=volunteers,
        applications=applications,
        hours=hours,
        open_events=open_events,
        open_events_count=open_events_count,
        program_count=program_count
    )

# =========================================================
# PROGRAMS
# =========================================================

@app.route("/programs")
@login_required
def programs():
    with get_db() as db:
        rows = db.execute("""
            SELECT p.*,
                COUNT(DISTINCT e.id) AS event_count,
                COUNT(DISTINCT a.id) AS application_count
            FROM programs p
            LEFT JOIN events e ON e.program_id=p.id
            LEFT JOIN applications a ON a.event_id=e.id
            GROUP BY p.id
            ORDER BY p.title
        """).fetchall()

    return render_template("programs.html", programs=rows)


@app.route("/programs/new", methods=["GET", "POST"])
@roles_required("admin")
def new_program():
    if request.method == "POST":
        title = request.form.get("title", "").strip()

        if not title:
            flash("Введите название программы.", "error")
            return redirect(url_for("new_program"))

        with get_db() as db:
            db.execute("""
                INSERT INTO programs(title,category,description,coordinator,status)
                VALUES(?,?,?,?,?)
            """, (
                title,
                request.form.get("category", "Другое"),
                request.form.get("description", "").strip(),
                request.form.get("coordinator", "").strip(),
                request.form.get("status", "Активна")
            ))

        flash("Программа создана.", "success")
        return redirect(url_for("programs"))

    return render_template("program_form.html", program=None)


@app.route("/programs/<int:program_id>/edit", methods=["GET", "POST"])
@roles_required("admin")
def edit_program(program_id):
    with get_db() as db:
        program = db.execute(
            "SELECT * FROM programs WHERE id=?",
            (program_id,)
        ).fetchone()

        if not program:
            abort(404)

        if request.method == "POST":
            title = request.form.get("title", "").strip()

            if not title:
                flash("Введите название программы.", "error")
                return redirect(url_for("edit_program", program_id=program_id))

            db.execute("""
                UPDATE programs
                SET title=?,category=?,description=?,coordinator=?,status=?
                WHERE id=?
            """, (
                title,
                request.form.get("category", "Другое"),
                request.form.get("description", "").strip(),
                request.form.get("coordinator", "").strip(),
                request.form.get("status", "Активна"),
                program_id
            ))

            flash("Программа обновлена.", "success")
            return redirect(url_for("programs"))

    return render_template("program_form.html", program=program)


@app.route("/programs/<int:program_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_program(program_id):
    with get_db() as db:
        linked = db.execute(
            "SELECT COUNT(*) FROM events WHERE program_id=?",
            (program_id,)
        ).fetchone()[0]

        if linked:
            flash(
                "Нельзя удалить программу, к которой привязаны мероприятия.",
                "error"
            )
            return redirect(url_for("programs"))

        db.execute("DELETE FROM programs WHERE id=?", (program_id,))

    flash("Программа удалена.", "success")
    return redirect(url_for("programs"))


# =========================================================
# EVENTS
# =========================================================

@app.route("/events/new", methods=["GET", "POST"])
@roles_required("admin")
def new_event():
    with get_db() as db:
        program_list = db.execute(
            "SELECT id,title FROM programs ORDER BY title"
        ).fetchall()

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        event_date = request.form.get("event_date", "").strip()

        try:
            datetime.strptime(event_date, "%Y-%m-%d")
        except ValueError:
            flash("Укажите корректную дату мероприятия.", "error")
            return redirect(url_for("new_event"))

        if not title:
            flash("Введите название мероприятия.", "error")
            return redirect(url_for("new_event"))

        try:
            capacity = max(0, int(request.form.get("capacity", 0)))
        except ValueError:
            capacity = 0

        with get_db() as db:
            db.execute("""
                INSERT INTO events
                (title,event_date,location,description,status,
                 program_id,category,capacity)
                VALUES(?,?,?,?,?,?,?,?)
            """, (
                title,
                event_date,
                request.form.get("location", "").strip(),
                request.form.get("description", "").strip(),
                request.form.get("status", "Открыта регистрация"),
                request.form.get("program_id") or None,
                request.form.get("category", "Другое"),
                capacity
            ))

        flash("Мероприятие создано.", "success")
        return redirect(url_for("index"))

    return render_template(
        "event_form.html",
        event=None,
        programs=program_list,
        page_title="Новое мероприятие"
    )


@app.route("/events/<int:event_id>/edit", methods=["GET", "POST"])
@roles_required("admin")
def edit_event(event_id):
    with get_db() as db:
        event = db.execute(
            "SELECT * FROM events WHERE id=?",
            (event_id,)
        ).fetchone()

        if not event:
            abort(404)

        program_list = db.execute(
            "SELECT id,title FROM programs ORDER BY title"
        ).fetchall()

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            event_date = request.form.get("event_date", "").strip()

            try:
                datetime.strptime(event_date, "%Y-%m-%d")
            except ValueError:
                flash("Укажите корректную дату.", "error")
                return redirect(url_for("edit_event", event_id=event_id))

            if not title:
                flash("Введите название мероприятия.", "error")
                return redirect(url_for("edit_event", event_id=event_id))

            try:
                capacity = max(0, int(request.form.get("capacity", 0)))
            except ValueError:
                capacity = 0

            db.execute("""
                UPDATE events
                SET title=?,event_date=?,location=?,description=?,
                    status=?,program_id=?,category=?,capacity=?
                WHERE id=?
            """, (
                title,
                event_date,
                request.form.get("location", "").strip(),
                request.form.get("description", "").strip(),
                request.form.get("status", "Открыта регистрация"),
                request.form.get("program_id") or None,
                request.form.get("category", "Другое"),
                capacity,
                event_id
            ))

            flash("Мероприятие обновлено.", "success")
            return redirect(url_for("event_detail", event_id=event_id))

    return render_template(
        "event_form.html",
        event=event,
        programs=program_list,
        page_title="Редактирование мероприятия"
    )


@app.route("/events/<int:event_id>")
@login_required
def event_detail(event_id):
    with get_db() as db:
        event = db.execute("""
            SELECT e.*,p.title AS program_title,
                (SELECT COUNT(*) FROM applications a
                 WHERE a.event_id=e.id) AS participants
            FROM events e
            LEFT JOIN programs p ON p.id=e.program_id
            WHERE e.id=?
        """, (event_id,)).fetchone()

        if not event:
            abort(404)

        participants = db.execute("""
            SELECT a.id AS application_id,a.hours,a.status,
                   a.attendance_confirmed,a.created_at,
                   v.full_name,v.email
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            WHERE a.event_id=?
            ORDER BY v.full_name
        """, (event_id,)).fetchall()

        application = db.execute("""
            SELECT a.id,a.status
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            WHERE a.event_id=? AND v.email=?
        """, (event_id, current_email())).fetchone()

    return render_template(
        "event_detail.html",
        event=event,
        participants=participants,
        current_application=application
    )


@app.route("/events/<int:event_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_event(event_id):
    with get_db() as db:
        db.execute("DELETE FROM events WHERE id=?", (event_id,))

    flash("Мероприятие удалено.", "success")
    return redirect(url_for("index"))


@app.route("/events/<int:event_id>/register", methods=["POST"])
@roles_required("employee")
def register(event_id):
    with get_db() as db:
        event = db.execute(
            "SELECT * FROM events WHERE id=?",
            (event_id,)
        ).fetchone()

        if not event:
            abort(404)

        if event["status"] != "Открыта регистрация":
            flash("Регистрация на мероприятие закрыта.", "error")
            return redirect(url_for("event_detail", event_id=event_id))

        user = db.execute(
            "SELECT * FROM users WHERE id=?",
            (session["user_id"],)
        ).fetchone()

        db.execute("""
            INSERT OR IGNORE INTO volunteers(full_name,email)
            VALUES(?,?)
        """, (user["full_name"], user["email"]))

        volunteer = db.execute(
            "SELECT id FROM volunteers WHERE email=?",
            (user["email"],)
        ).fetchone()

        participant_count = db.execute(
            "SELECT COUNT(*) FROM applications WHERE event_id=?",
            (event_id,)
        ).fetchone()[0]

        if event["capacity"] and participant_count >= event["capacity"]:
            flash("Свободных мест на мероприятии больше нет.", "error")
            return redirect(url_for("event_detail", event_id=event_id))

        existing = db.execute("""
            SELECT id FROM applications
            WHERE volunteer_id=? AND event_id=?
        """, (volunteer["id"], event_id)).fetchone()

        if existing:
            flash("Вы уже записаны на это мероприятие.", "error")
        else:
            db.execute("""
                INSERT INTO applications(volunteer_id,event_id,status)
                VALUES(?,?,'Подана')
            """, (volunteer["id"], event_id))

            db.execute("""
                INSERT INTO notifications(user_id,title,message)
                VALUES(?,?,?)
            """, (
                user["id"],
                "Регистрация выполнена",
                f"Вы записались на мероприятие «{event['title']}»."
            ))

            flash("Вы успешно записались на мероприятие.", "success")

    return redirect(url_for("event_detail", event_id=event_id))


@app.route("/applications/<int:application_id>/cancel", methods=["POST"])
@login_required
def cancel_application(application_id):
    with get_db() as db:
        application = db.execute("""
            SELECT a.*,v.email
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            WHERE a.id=?
        """, (application_id,)).fetchone()

        if not application:
            abort(404)

        if (
            session.get("role") != "admin"
            and application["email"] != current_email()
        ):
            abort(403)

        db.execute(
            "DELETE FROM applications WHERE id=?",
            (application_id,)
        )

    flash("Запись отменена.", "success")

    if session.get("role") == "employee":
        return redirect(url_for("profile"))

    return redirect(url_for("event_detail", event_id=application["event_id"]))


@app.route("/applications/<int:application_id>/status", methods=["POST"])
@roles_required("admin")
def update_application_status(application_id):
    status = request.form.get("status", "Подана")

    if status not in ["Подана", "Подтверждена", "Отклонена", "Участие завершено"]:
        abort(400)

    with get_db() as db:
        application = db.execute("""
            SELECT a.id,a.event_id,v.email,u.id AS user_id
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            LEFT JOIN users u ON u.email=v.email
            WHERE a.id=?
        """, (application_id,)).fetchone()

        if not application:
            abort(404)

        db.execute("""
            UPDATE applications
            SET status=?,attendance_confirmed=?
            WHERE id=?
        """, (
            status,
            1 if status == "Участие завершено" else 0,
            application_id
        ))

        if application["user_id"]:
            db.execute("""
                INSERT INTO notifications(user_id,title,message)
                VALUES(?,?,?)
            """, (
                application["user_id"],
                "Обновление заявки",
                f"Статус вашей заявки изменён: {status}."
            ))

    flash("Статус заявки обновлён.", "success")
    return redirect(url_for("event_detail", event_id=application["event_id"]))


@app.route("/applications/<int:application_id>/hours", methods=["POST"])
@roles_required("admin")
def update_hours(application_id):
    try:
        hours = float(request.form.get("hours", "0"))
        if hours < 0 or hours > 1000:
            raise ValueError
    except ValueError:
        flash("Введите корректное количество часов.", "error")
        return redirect(request.referrer or url_for("index"))

    with get_db() as db:
        application = db.execute(
            "SELECT event_id FROM applications WHERE id=?",
            (application_id,)
        ).fetchone()

        if not application:
            abort(404)

        db.execute(
            "UPDATE applications SET hours=? WHERE id=?",
            (hours, application_id)
        )

        user = db.execute("""
            SELECT u.id
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            JOIN users u ON u.email=v.email
            WHERE a.id=?
        """, (application_id,)).fetchone()

    if user:
        update_achievements(user["id"])

    flash("Волонтёрские часы сохранены.", "success")
    return redirect(url_for(
        "event_detail",
        event_id=application["event_id"]
    ))


# =========================================================
# CALENDAR
# =========================================================

@app.route("/calendar")
@login_required
def calendar():
    month = request.args.get("month", "")

    with get_db() as db:
        if month:
            events = db.execute("""
                SELECT e.*,p.title AS program_title
                FROM events e
                LEFT JOIN programs p ON p.id=e.program_id
                WHERE substr(e.event_date,1,7)=?
                ORDER BY e.event_date
            """, (month,)).fetchall()
        else:
            events = db.execute("""
                SELECT e.*,p.title AS program_title
                FROM events e
                LEFT JOIN programs p ON p.id=e.program_id
                ORDER BY e.event_date
            """).fetchall()

    return render_template("calendar.html", events=events, selected_month=month)


# =========================================================
# VOLUNTEERS AND USERS
# =========================================================

@app.route("/volunteers")
@roles_required("admin")
def volunteers_page():
    with get_db() as db:
        people = db.execute("""
            SELECT v.id,v.full_name,v.email,
                COUNT(a.id) AS event_count,
                COALESCE(SUM(a.hours),0) AS total_hours
            FROM volunteers v
            LEFT JOIN applications a ON a.volunteer_id=v.id
            GROUP BY v.id
            ORDER BY total_hours DESC,v.full_name
        """).fetchall()

    return render_template("volunteers.html", volunteers=people)


@app.route("/users")
@roles_required("admin")
def users_page():
    with get_db() as db:
        users = db.execute("""
            SELECT id,username,full_name,email,role,department,position,created_at
            FROM users
            ORDER BY full_name
        """).fetchall()

    return render_template("users.html", users=users)


@app.route("/users/<int:user_id>/role", methods=["POST"])
@roles_required("admin")
def update_user_role(user_id):
    role = request.form.get("role")

    if role not in ["admin", "employee"]:
        abort(400)

    if user_id == session["user_id"]:
        flash("Нельзя изменить собственную роль.", "error")
        return redirect(url_for("users_page"))

    with get_db() as db:
        db.execute(
            "UPDATE users SET role=? WHERE id=?",
            (role, user_id)
        )

    flash("Роль пользователя обновлена.", "success")
    return redirect(url_for("users_page"))


# =========================================================
# EMPLOYEE PROFILE
# =========================================================

@app.route("/profile")
@roles_required("employee")
def profile():
    with get_db() as db:
        user = db.execute(
            "SELECT * FROM users WHERE id=?",
            (session["user_id"],)
        ).fetchone()

        applications = db.execute("""
            SELECT a.id AS application_id,a.hours,a.status,
                   a.created_at,e.id AS event_id,e.title,
                   e.event_date,e.location,e.status AS event_status
            FROM applications a
            JOIN volunteers v ON v.id=a.volunteer_id
            JOIN events e ON e.id=a.event_id
            WHERE v.email=?
            ORDER BY e.event_date DESC
        """, (user["email"],)).fetchall()

        total_hours = sum(row["hours"] for row in applications)

        total_events = len(applications)

    update_achievements(session["user_id"])

    return render_template(
        "profile.html",
        user=user,
        applications=applications,
        total_events=total_events,
        total_hours=total_hours
    )


# =========================================================
# NOTIFICATIONS
# =========================================================

@app.route("/notifications")
@login_required
def notifications():
    with get_db() as db:
        items = db.execute("""
            SELECT * FROM notifications
            WHERE user_id=?
            ORDER BY created_at DESC
        """, (session["user_id"],)).fetchall()

    return render_template("notifications.html", notifications=items)


@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notification_id):
    with get_db() as db:
        db.execute("""
            UPDATE notifications SET is_read=1
            WHERE id=? AND user_id=?
        """, (notification_id, session["user_id"]))

    return redirect(url_for("notifications"))


@app.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    with get_db() as db:
        db.execute("""
            UPDATE notifications SET is_read=1
            WHERE user_id=?
        """, (session["user_id"],))

    flash("Уведомления отмечены как прочитанные.", "success")
    return redirect(url_for("notifications"))


# =========================================================
# ACHIEVEMENTS AND LEADERBOARD
# =========================================================

@app.route("/achievements")
@login_required
def achievements():
    update_achievements(session["user_id"])

    with get_db() as db:
        items = db.execute("""
            SELECT a.*,
                CASE WHEN ua.id IS NULL THEN 0 ELSE 1 END AS earned,
                ua.earned_at
            FROM achievements a
            LEFT JOIN user_achievements ua
                ON ua.achievement_id=a.id AND ua.user_id=?
            ORDER BY a.threshold_hours
        """, (session["user_id"],)).fetchall()

    return render_template("achievements.html", achievements=items)


@app.route("/leaderboard")
@login_required
def leaderboard():
    with get_db() as db:
        rows = db.execute("""
            SELECT v.full_name,
                   COALESCE(SUM(a.hours),0) AS total_hours,
                   COUNT(a.id) AS event_count
            FROM volunteers v
            LEFT JOIN applications a ON a.volunteer_id=v.id
            GROUP BY v.id
            ORDER BY total_hours DESC,v.full_name
        """).fetchall()

    return render_template("leaderboard.html", leaderboard=rows)


# =========================================================
# ANALYTICS AND REPORTS
# =========================================================

@app.route("/analytics")
@roles_required("admin")
def analytics():
    with get_db() as db:
        total_hours = db.execute(
            "SELECT COALESCE(SUM(hours),0) FROM applications"
        ).fetchone()[0]

        total_people = db.execute(
            "SELECT COUNT(*) FROM volunteers"
        ).fetchone()[0]

        total_events = db.execute(
            "SELECT COUNT(*) FROM events"
        ).fetchone()[0]

        total_programs = db.execute(
            "SELECT COUNT(*) FROM programs"
        ).fetchone()[0]

        categories = db.execute("""
            SELECT category,COUNT(*) AS event_count
            FROM events
            GROUP BY category
            ORDER BY event_count DESC
        """).fetchall()

        monthly = db.execute("""
            SELECT substr(e.event_date,1,7) AS month,
                   COUNT(DISTINCT e.id) AS events,
                   COUNT(a.id) AS applications,
                   COALESCE(SUM(a.hours),0) AS hours
            FROM events e
            LEFT JOIN applications a ON a.event_id=e.id
            GROUP BY substr(e.event_date,1,7)
            ORDER BY month
        """).fetchall()

    return render_template(
        "analytics.html",
        total_hours=total_hours,
        total_people=total_people,
        total_events=total_events,
        total_programs=total_programs,
        categories=categories,
        monthly=monthly
    )


@app.route("/reports")
@roles_required("admin")
def reports():
    with get_db() as db:
        summary = db.execute("""
            SELECT e.id,e.title,e.event_date,
                   COUNT(a.id) AS participants,
                   COALESCE(SUM(a.hours),0) AS hours
            FROM events e
            LEFT JOIN applications a ON a.event_id=e.id
            GROUP BY e.id
            ORDER BY e.event_date
        """).fetchall()

        total_hours = db.execute(
            "SELECT COALESCE(SUM(hours),0) FROM applications"
        ).fetchone()[0]

        total_people = db.execute(
            "SELECT COUNT(*) FROM volunteers"
        ).fetchone()[0]

    return render_template(
        "reports.html",
        summary=summary,
        total_hours=total_hours,
        total_people=total_people
    )


@app.route("/reports/export")
@roles_required("admin")
def export_report():
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")

    writer.writerow([
        "Мероприятие", "Дата", "Участники", "Волонтёрские часы"
    ])

    with get_db() as db:
        rows = db.execute("""
            SELECT e.title,e.event_date,COUNT(a.id),
                   COALESCE(SUM(a.hours),0)
            FROM events e
            LEFT JOIN applications a ON a.event_id=e.id
            GROUP BY e.id
            ORDER BY e.event_date
        """).fetchall()

    for row in rows:
        writer.writerow(list(row))

    response = make_response("\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        "attachment; filename=volunteerhub_report.csv"
    )
    return response


# =========================================================
# SETTINGS
# =========================================================

@app.route("/settings")
@roles_required("admin")
def settings():
    return render_template("settings.html")


# =========================================================
# ERROR PAGES
# =========================================================

@app.errorhandler(403)
def forbidden(_):
    return render_template(
        "error.html",
        code=403,
        message="У вас недостаточно прав для этого действия."
    ), 403


@app.errorhandler(404)
def not_found(_):
    return render_template(
        "error.html",
        code=404,
        message="Запрашиваемая страница не найдена."
    ), 404


if __name__ == "__main__":
    init_db()
    app.run(debug=False)
