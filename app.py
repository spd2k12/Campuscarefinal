from flask import Flask, render_template, request, redirect, url_for, session, flash, g
import sqlite3, os
from pathlib import Path
from functools import wraps
from datetime import datetime

BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("CAMPUSCARE_DB_PATH", str(BASE / "instance" / "campuscare.db")))
app = Flask(__name__)
app.secret_key = os.environ.get("CAMPUSCARE_SECRET", "change-this-demo-secret-key")

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
      password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('student','staff','admin')),
      department TEXT DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS complaints(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL,
      location TEXT NOT NULL, priority TEXT NOT NULL DEFAULT 'Medium',
      status TEXT NOT NULL DEFAULT 'Submitted',
      student_id INTEGER NOT NULL, staff_id INTEGER,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      resolution_note TEXT DEFAULT '',
      FOREIGN KEY(student_id) REFERENCES users(id),
      FOREIGN KEY(staff_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS feedback(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      complaint_id INTEGER UNIQUE NOT NULL,
      student_id INTEGER NOT NULL, rating INTEGER NOT NULL,
      comments TEXT DEFAULT '',
      FOREIGN KEY(complaint_id) REFERENCES complaints(id),
      FOREIGN KEY(student_id) REFERENCES users(id)
    );
    """)
    # Demo accounts only; replace passwords before any non-classroom use.
    demos = [
      ("Campus Administrator","admin@campuscare.local","admin123","admin","Administration"),
      ("Maintenance Staff","staff@campuscare.local","staff123","staff","Maintenance"),
      ("Demo Student","student@campuscare.local","student123","student","CSE")
    ]
    for row in demos:
        conn.execute("INSERT OR IGNORE INTO users(name,email,password,role,department) VALUES(?,?,?,?,?)", row)
    conn.commit()
    conn.close()

def login_required(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login"))
            if role and session.get("role") != role and session.get("role") != "admin":
                flash("You do not have permission to access that page.", "danger")
                return redirect(url_for("dashboard"))
            return fn(*args, **kwargs)
        return wrapped
    return decorator

@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("home.html")

@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        name=request.form.get("name","").strip()
        email=request.form.get("email","").strip().lower()
        password=request.form.get("password","")
        dept=request.form.get("department","").strip()
        if not name or not email or len(password)<6:
            flash("Enter all details. Password must contain at least 6 characters.", "danger")
        else:
            try:
                db().execute("INSERT INTO users(name,email,password,role,department) VALUES(?,?,?,?,?)",
                             (name,email,password,"student",dept))
                db().commit()
                flash("Registration successful. Please log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email address is already registered.", "danger")
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        email=request.form.get("email","").strip().lower()
        password=request.form.get("password","")
        user=db().execute("SELECT * FROM users WHERE email=? AND password=?",(email,password)).fetchone()
        if user:
            session.clear()
            session.update(user_id=user["id"], name=user["name"], role=user["role"], email=user["email"])
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required()
def dashboard():
    role=session["role"]
    if role=="student":
        rows=db().execute("SELECT * FROM complaints WHERE student_id=? ORDER BY id DESC",(session["user_id"],)).fetchall()
    elif role=="staff":
        rows=db().execute("""SELECT c.*,u.name AS student_name FROM complaints c
          JOIN users u ON u.id=c.student_id WHERE c.staff_id=? OR c.staff_id IS NULL ORDER BY c.id DESC""",
          (session["user_id"],)).fetchall()
    else:
        rows=db().execute("""SELECT c.*,u.name AS student_name FROM complaints c
          JOIN users u ON u.id=c.student_id ORDER BY c.id DESC""").fetchall()
    stats={}
    for s in ["Submitted","Assigned","In Progress","Resolved","Rejected"]:
        stats[s]=db().execute("SELECT COUNT(*) FROM complaints WHERE status=?",(s,)).fetchone()[0]
    staff=db().execute("SELECT id,name FROM users WHERE role='staff' ORDER BY name").fetchall() if role=="admin" else []
    return render_template("dashboard.html", complaints=rows, stats=stats, staff=staff)

@app.route("/complaint/new", methods=["GET","POST"])
@login_required("student")
def new_complaint():
    if request.method=="POST":
        title=request.form.get("title","").strip()
        category=request.form.get("category","").strip()
        desc=request.form.get("description","").strip()
        location=request.form.get("location","").strip()
        priority=request.form.get("priority","Medium")
        if not all([title,category,desc,location]) or priority not in ["Low","Medium","High"]:
            flash("Please complete all fields with valid values.", "danger")
        else:
            now=datetime.now().strftime("%Y-%m-%d %H:%M")
            db().execute("""INSERT INTO complaints(title,category,description,location,priority,student_id,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?)""",(title,category,desc,location,priority,session["user_id"],now,now))
            db().commit()
            cid=db().execute("SELECT last_insert_rowid()").fetchone()[0]
            flash(f"Complaint CC-{cid:04d} submitted successfully.", "success")
            return redirect(url_for("dashboard"))
    return render_template("new_complaint.html")

@app.route("/complaint/<int:cid>")
@login_required()
def complaint_detail(cid):
    c=db().execute("""SELECT c.*,s.name AS student_name,t.name AS staff_name
      FROM complaints c JOIN users s ON s.id=c.student_id
      LEFT JOIN users t ON t.id=c.staff_id WHERE c.id=?""",(cid,)).fetchone()
    if not c:
        flash("Complaint not found.", "danger"); return redirect(url_for("dashboard"))
    if session["role"]=="student" and c["student_id"]!=session["user_id"]:
        flash("You cannot view another student's complaint.", "danger"); return redirect(url_for("dashboard"))
    if session["role"]=="staff" and c["staff_id"] not in (None,session["user_id"]):
        flash("This complaint is assigned to another staff member.", "danger"); return redirect(url_for("dashboard"))
    staff=db().execute("SELECT id,name FROM users WHERE role='staff' ORDER BY name").fetchall() if session["role"]=="admin" else []
    return render_template("detail.html", c=c, staff=staff)

@app.route("/complaint/<int:cid>/assign", methods=["POST"])
@login_required("admin")
def assign(cid):
    staff_id=request.form.get("staff_id")
    staff=db().execute("SELECT id FROM users WHERE id=? AND role='staff'",(staff_id,)).fetchone()
    if not staff:
        flash("Select a valid staff member.", "danger")
    else:
        db().execute("UPDATE complaints SET staff_id=?,status='Assigned',updated_at=? WHERE id=?",
                     (staff_id,datetime.now().strftime("%Y-%m-%d %H:%M"),cid))
        db().commit(); flash("Complaint assigned.", "success")
    return redirect(url_for("complaint_detail",cid=cid))

@app.route("/complaint/<int:cid>/update", methods=["POST"])
@login_required("staff")
def update_complaint(cid):
    status=request.form.get("status")
    note=request.form.get("resolution_note","").strip()
    allowed=["Assigned","In Progress","Resolved","Rejected"]
    c=db().execute("SELECT * FROM complaints WHERE id=?",(cid,)).fetchone()
    if not c or (c["staff_id"] not in (None,session["user_id"]) and session["role"]!="admin"):
        flash("Complaint unavailable for update.", "danger")
    elif status not in allowed:
        flash("Invalid status.", "danger")
    else:
        db().execute("""UPDATE complaints SET status=?,staff_id=COALESCE(staff_id,?),resolution_note=?,updated_at=?
          WHERE id=?""",(status,session["user_id"],note,datetime.now().strftime("%Y-%m-%d %H:%M"),cid))
        db().commit(); flash("Complaint status updated.", "success")
    return redirect(url_for("complaint_detail",cid=cid))

@app.route("/complaint/<int:cid>/feedback", methods=["POST"])
@login_required("student")
def feedback(cid):
    c=db().execute("SELECT * FROM complaints WHERE id=? AND student_id=?",(cid,session["user_id"])).fetchone()
    rating=request.form.get("rating","")
    if not c or c["status"]!="Resolved" or rating not in ["1","2","3","4","5"]:
        flash("Feedback is available only for your resolved complaints.", "danger")
    else:
        db().execute("INSERT OR REPLACE INTO feedback(complaint_id,student_id,rating,comments) VALUES(?,?,?,?)",
                     (cid,session["user_id"],int(rating),request.form.get("comments","").strip()))
        db().commit(); flash("Thank you for your feedback.", "success")
    return redirect(url_for("complaint_detail",cid=cid))

@app.route("/admin/users")
@login_required("admin")
def users():
    rows=db().execute("SELECT id,name,email,role,department FROM users ORDER BY role,name").fetchall()
    return render_template("users.html", users=rows)

@app.route("/admin/report")
@login_required("admin")
def report():
    rows=db().execute("""SELECT c.id,c.title,c.category,c.location,c.priority,c.status,c.created_at,
      s.name AS student,COALESCE(t.name,'Unassigned') AS staff
      FROM complaints c JOIN users s ON s.id=c.student_id
      LEFT JOIN users t ON t.id=c.staff_id ORDER BY c.id DESC""").fetchall()
    return render_template("report.html", rows=rows)

@app.context_processor
def inject_globals():
    return {"current_year":datetime.now().year}

# Initialize database tables and demo accounts for Render/Gunicorn too.
init_db()

if __name__ == "__main__":
    app.run(debug=True)
