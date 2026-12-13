"""Blogging Platform - a simple Tkinter desktop app that talks directly to MySQL.

No API and no backend server: the UI opens database connections itself.
Run:  python app.py
"""

import configparser
import hashlib
import hmac
import os
import re
import secrets
import sys
import tkinter as tk
import traceback
from datetime import datetime
from tkinter import messagebox, ttk

import mysql.connector

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_config():
    """Read DB settings from config.ini, then environment variables, then defaults."""
    cfg = {
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "password": "",
        "database": "bloggingplatform",
    }
    parser = configparser.ConfigParser()
    if parser.read(os.path.join(BASE_DIR, "config.ini")) and parser.has_section("database"):
        section = parser["database"]
        for key in cfg:
            if key in section:
                cfg[key] = section[key]
    env_map = {
        "host": "DB_HOST",
        "port": "DB_PORT",
        "user": "DB_USER",
        "password": "DB_PASSWORD",
        "database": "DB_NAME",
    }
    for key, env_name in env_map.items():
        if os.environ.get(env_name):
            cfg[key] = os.environ[env_name]
    cfg["port"] = int(cfg["port"])
    return cfg


# --------------------------------------------------------------------------
# Password hashing (salted PBKDF2 from the standard library)
# --------------------------------------------------------------------------

PBKDF2_ROUNDS = 200_000


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, rounds, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds))
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), expected)


# --------------------------------------------------------------------------
# Database layer
# --------------------------------------------------------------------------


class Database:
    def __init__(self, config):
        self.config = config

    def _connect(self):
        return mysql.connector.connect(**self.config)

    def check(self):
        self._connect().close()

    def fetch_all(self, sql, params=()):
        conn = self._connect()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute(sql, params)
            return cur.fetchall()
        finally:
            conn.close()

    def fetch_one(self, sql, params=()):
        rows = self.fetch_all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(sql, params)
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    # ---- users ----------------------------------------------------------

    def create_user(self, name, email, password, dob):
        return self.execute(
            "INSERT INTO Users (name, email, password_hash, date_of_birth) VALUES (%s, %s, %s, %s)",
            (name, email, hash_password(password), dob),
        )

    def authenticate(self, email, password):
        user = self.fetch_one("SELECT * FROM Users WHERE email = %s", (email,))
        if user and verify_password(password, user["password_hash"]):
            self.execute("UPDATE Users SET last_login = NOW() WHERE user_id = %s", (user["user_id"],))
            return user
        return None

    # ---- posts ----------------------------------------------------------

    def save_post(self, user_id, title, body, category, tags, post_id=None):
        """Insert or update a post together with its category and tags in one transaction."""
        conn = self._connect()
        try:
            cur = conn.cursor()

            category_id = None
            if category:
                cur.execute("SELECT category_id FROM Categories WHERE name = %s", (category,))
                row = cur.fetchone()
                if row:
                    category_id = row[0]
                else:
                    cur.execute("INSERT INTO Categories (name) VALUES (%s)", (category,))
                    category_id = cur.lastrowid

            if post_id is None:
                cur.execute(
                    "INSERT INTO Posts (user_id, title, body, category_id) VALUES (%s, %s, %s, %s)",
                    (user_id, title, body, category_id),
                )
                post_id = cur.lastrowid
            else:
                cur.execute(
                    "UPDATE Posts SET title = %s, body = %s, category_id = %s "
                    "WHERE post_id = %s AND user_id = %s",
                    (title, body, category_id, post_id, user_id),
                )
                cur.execute("DELETE FROM PostTags WHERE post_id = %s", (post_id,))

            for tag in tags:
                cur.execute("SELECT tag_id FROM Tags WHERE tag = %s", (tag,))
                row = cur.fetchone()
                if row:
                    tag_id = row[0]
                else:
                    cur.execute("INSERT INTO Tags (tag) VALUES (%s)", (tag,))
                    tag_id = cur.lastrowid
                cur.execute("INSERT IGNORE INTO PostTags (post_id, tag_id) VALUES (%s, %s)", (post_id, tag_id))

            conn.commit()
            return post_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_post(self, post_id):
        post = self.fetch_one(
            """SELECT p.*, u.name AS author, c.name AS category
               FROM Posts p
               JOIN Users u ON u.user_id = p.user_id
               LEFT JOIN Categories c ON c.category_id = p.category_id
               WHERE p.post_id = %s""",
            (post_id,),
        )
        if post:
            post["tags"] = [
                r["tag"]
                for r in self.fetch_all(
                    "SELECT t.tag FROM Tags t JOIN PostTags pt ON pt.tag_id = t.tag_id "
                    "WHERE pt.post_id = %s ORDER BY t.tag",
                    (post_id,),
                )
            ]
        return post

    def delete_post(self, post_id, user_id):
        self.execute("DELETE FROM Posts WHERE post_id = %s AND user_id = %s", (post_id, user_id))

    def list_posts(self, user_id=None, search="", category=""):
        sql = """SELECT p.post_id, p.title, p.created_at, u.name AS author,
                        COALESCE(c.name, '-') AS category
                 FROM Posts p
                 JOIN Users u ON u.user_id = p.user_id
                 LEFT JOIN Categories c ON c.category_id = p.category_id
                 WHERE 1 = 1"""
        params = []
        if user_id is not None:
            sql += " AND p.user_id = %s"
            params.append(user_id)
        if search:
            sql += " AND (p.title LIKE %s OR p.body LIKE %s)"
            params += [f"%{search}%", f"%{search}%"]
        if category:
            sql += " AND c.name = %s"
            params.append(category)
        sql += " ORDER BY p.created_at DESC LIMIT 300"
        return self.fetch_all(sql, params)

    def list_categories(self):
        return [r["name"] for r in self.fetch_all("SELECT name FROM Categories ORDER BY name")]

    # ---- comments -------------------------------------------------------

    def list_comments(self, post_id):
        return self.fetch_all(
            """SELECT c.title, c.comment, c.created_at, u.name AS author
               FROM Comments c JOIN Users u ON u.user_id = c.user_id
               WHERE c.post_id = %s ORDER BY c.created_at""",
            (post_id,),
        )

    def add_comment(self, post_id, user_id, title, comment):
        self.execute(
            "INSERT INTO Comments (post_id, user_id, title, comment) VALUES (%s, %s, %s, %s)",
            (post_id, user_id, title, comment),
        )

    # ---- profile --------------------------------------------------------

    def profile_stats(self, user_id):
        return self.fetch_one(
            """SELECT
                 (SELECT COUNT(*) FROM Posts WHERE user_id = %s) AS posts,
                 (SELECT COUNT(*) FROM Comments WHERE user_id = %s) AS comments""",
            (user_id, user_id),
        )


# --------------------------------------------------------------------------
# UI helpers
# --------------------------------------------------------------------------


def fmt_date(value):
    return value.strftime("%d %b %Y, %H:%M") if value else "-"


def parse_tags(raw):
    seen, tags = set(), []
    for tag in (t.strip() for t in raw.split(",")):
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
    return tags


class PostList(ttk.Frame):
    """A Treeview that lists posts and reports the selected post id."""

    def __init__(self, parent, on_open):
        super().__init__(parent)
        columns = ("title", "author", "category", "date")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        for col, text, width in (
            ("title", "Title", 380),
            ("author", "Author", 120),
            ("category", "Category", 110),
            ("date", "Created", 150),
        ):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: on_open())

    def load(self, rows):
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            self.tree.insert(
                "", "end", iid=str(r["post_id"]),
                values=(r["title"], r["author"], r["category"], fmt_date(r["created_at"])),
            )

    def selected_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None


# --------------------------------------------------------------------------
# Windows and tabs
# --------------------------------------------------------------------------


class PostViewer(tk.Toplevel):
    """Shows one post with its comments and a form to add a comment."""

    def __init__(self, app, post_id):
        super().__init__(app)
        self.app, self.post_id = app, post_id
        self.geometry("760x680")

        post = app.db.get_post(post_id)
        if not post:
            messagebox.showerror("Not found", "This post no longer exists.", parent=self)
            self.destroy()
            return
        self.title(post["title"])

        head = ttk.Frame(self, padding=10)
        head.pack(fill="x")
        ttk.Label(head, text=post["title"], font=("Segoe UI", 15, "bold"), wraplength=720).pack(anchor="w")
        meta = f"By {post['author']}  |  {fmt_date(post['created_at'])}  |  Category: {post['category'] or '-'}"
        ttk.Label(head, text=meta, foreground="#555").pack(anchor="w", pady=(2, 0))
        if post["tags"]:
            ttk.Label(head, text="Tags: " + ", ".join(post["tags"]), foreground="#555").pack(anchor="w")

        body = tk.Text(self, wrap="word", height=14, padx=8, pady=6)
        body.insert("1.0", post["body"])
        body.configure(state="disabled")
        body.pack(fill="both", expand=True, padx=10)

        ttk.Separator(self).pack(fill="x", padx=10, pady=8)
        ttk.Label(self, text="Comments", font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10)
        self.comments = tk.Text(self, wrap="word", height=8, padx=8, pady=6, state="disabled")
        self.comments.tag_configure("author", font=("Segoe UI", 9, "bold"))
        self.comments.tag_configure("meta", foreground="#777")
        self.comments.pack(fill="both", expand=True, padx=10, pady=(2, 8))

        form = ttk.Frame(self, padding=(10, 0, 10, 10))
        form.pack(fill="x")
        ttk.Label(form, text="Title").grid(row=0, column=0, sticky="w")
        self.c_title = ttk.Entry(form)
        self.c_title.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(form, text="Comment").grid(row=1, column=0, sticky="nw")
        self.c_text = tk.Text(form, height=3, wrap="word")
        self.c_text.grid(row=1, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(form, text="Add comment", command=self.add_comment).grid(row=2, column=1, sticky="e", pady=4)
        form.columnconfigure(1, weight=1)

        self.refresh_comments()

    def refresh_comments(self):
        rows = self.app.db.list_comments(self.post_id)
        self.comments.configure(state="normal")
        self.comments.delete("1.0", "end")
        if not rows:
            self.comments.insert("end", "No comments yet. Be the first!")
        for r in rows:
            self.comments.insert("end", f"{r['title']}\n", "author")
            self.comments.insert("end", f"{r['author']} - {fmt_date(r['created_at'])}\n", "meta")
            self.comments.insert("end", f"{r['comment']}\n\n")
        self.comments.configure(state="disabled")

    def add_comment(self):
        title = self.c_title.get().strip()
        text = self.c_text.get("1.0", "end").strip()
        if not title or not text:
            messagebox.showwarning("Missing text", "Please enter a title and a comment.", parent=self)
            return
        self.app.db.add_comment(self.post_id, self.app.user["user_id"], title[:255], text)
        self.c_title.delete(0, "end")
        self.c_text.delete("1.0", "end")
        self.refresh_comments()


class PostEditor(ttk.Frame):
    """Form for creating a new post or editing an existing one."""

    def __init__(self, parent, app, post=None, on_saved=None):
        super().__init__(parent, padding=14)
        self.app, self.post, self.on_saved = app, post, on_saved

        self.title_var = tk.StringVar(value=post["title"] if post else "")
        self.category_var = tk.StringVar(value=(post["category"] or "") if post else "")
        self.tags_var = tk.StringVar(value=", ".join(post["tags"]) if post else "")

        ttk.Label(self, text="Title").grid(row=0, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.title_var).grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(self, text="Category").grid(row=1, column=0, sticky="w")
        self.category_box = ttk.Combobox(self, textvariable=self.category_var)
        self.category_box.grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(self, text="Tags (comma separated)").grid(row=2, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.tags_var).grid(row=2, column=1, sticky="ew", pady=4)

        ttk.Label(self, text="Body").grid(row=3, column=0, sticky="nw")
        self.body = tk.Text(self, wrap="word", height=16)
        self.body.grid(row=3, column=1, sticky="nsew", pady=4)
        if post:
            self.body.insert("1.0", post["body"])

        label = "Save changes" if post else "Publish post"
        ttk.Button(self, text=label, command=self.save).grid(row=4, column=1, sticky="e", pady=8)

        self.columnconfigure(1, weight=1)
        self.rowconfigure(3, weight=1)
        self.refresh()

    def refresh(self):
        self.category_box["values"] = self.app.db.list_categories()

    def save(self):
        title = self.title_var.get().strip()
        body = self.body.get("1.0", "end").strip()
        category = self.category_var.get().strip()
        tags = parse_tags(self.tags_var.get())

        if not title or not body:
            messagebox.showwarning("Missing text", "Title and body are required.", parent=self)
            return
        if len(title) > 255 or len(category) > 100 or any(len(t) > 50 for t in tags):
            messagebox.showwarning(
                "Too long", "Limits: title 255, category 100 and each tag 50 characters.", parent=self
            )
            return

        post_id = self.post["post_id"] if self.post else None
        self.app.db.save_post(self.app.user["user_id"], title, body, category, tags, post_id)
        messagebox.showinfo("Saved", "Post saved successfully.", parent=self)

        if self.post is None:  # reset the form after publishing
            self.title_var.set("")
            self.category_var.set("")
            self.tags_var.set("")
            self.body.delete("1.0", "end")
            self.refresh()
        if self.on_saved:
            self.on_saved()


class HomeTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.search_var = tk.StringVar()
        self.category_var = tk.StringVar(value="All categories")

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="Search").pack(side="left")
        entry = ttk.Entry(bar, textvariable=self.search_var, width=30)
        entry.pack(side="left", padx=6)
        entry.bind("<Return>", lambda _e: self.refresh())
        self.category_box = ttk.Combobox(bar, textvariable=self.category_var, state="readonly", width=20)
        self.category_box.pack(side="left", padx=6)
        self.category_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="left", padx=6)
        ttk.Button(bar, text="Open post", command=self.open_selected).pack(side="right")

        self.posts = PostList(self, self.open_selected)
        self.posts.pack(fill="both", expand=True)

    def refresh(self):
        cats = ["All categories"] + self.app.db.list_categories()
        self.category_box["values"] = cats
        if self.category_var.get() not in cats:
            self.category_var.set("All categories")
        category = self.category_var.get()
        category = "" if category == "All categories" else category
        self.posts.load(self.app.db.list_posts(search=self.search_var.get().strip(), category=category))

    def open_selected(self):
        post_id = self.posts.selected_id()
        if post_id:
            PostViewer(self.app, post_id)


class MyPostsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="Open", command=self.open_selected).pack(side="left")
        ttk.Button(bar, text="Edit", command=self.edit_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="Delete", command=self.delete_selected).pack(side="left")
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")

        self.posts = PostList(self, self.open_selected)
        self.posts.pack(fill="both", expand=True)

    def refresh(self):
        self.posts.load(self.app.db.list_posts(user_id=self.app.user["user_id"]))

    def _selected(self):
        post_id = self.posts.selected_id()
        if not post_id:
            messagebox.showinfo("Select a post", "Please select a post first.")
        return post_id

    def open_selected(self):
        post_id = self._selected()
        if post_id:
            PostViewer(self.app, post_id)

    def edit_selected(self):
        post_id = self._selected()
        if not post_id:
            return
        post = self.app.db.get_post(post_id)
        window = tk.Toplevel(self.app)
        window.title("Edit post")
        window.geometry("720x560")

        def saved():
            window.destroy()
            self.refresh()

        PostEditor(window, self.app, post=post, on_saved=saved).pack(fill="both", expand=True)

    def delete_selected(self):
        post_id = self._selected()
        if post_id and messagebox.askyesno(
            "Delete post", "Delete this post and all its comments? This cannot be undone."
        ):
            self.app.db.delete_post(post_id, self.app.user["user_id"])
            self.refresh()


class ProfileTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=20)
        self.app = app
        self.labels = {}
        for row, (key, text) in enumerate(
            (
                ("name", "Name"),
                ("email", "Email"),
                ("dob", "Date of birth"),
                ("registered", "Member since"),
                ("last_login", "Last login"),
                ("posts", "Posts written"),
                ("comments", "Comments written"),
            )
        ):
            ttk.Label(self, text=text + ":", font=("Segoe UI", 10, "bold")).grid(
                row=row, column=0, sticky="w", pady=4, padx=(0, 16)
            )
            self.labels[key] = ttk.Label(self, text="")
            self.labels[key].grid(row=row, column=1, sticky="w", pady=4)

    def refresh(self):
        user = self.app.user
        stats = self.app.db.profile_stats(user["user_id"])
        values = {
            "name": user["name"],
            "email": user["email"],
            "dob": user["date_of_birth"].strftime("%d %b %Y") if user["date_of_birth"] else "-",
            "registered": fmt_date(user["registration_date"]),
            "last_login": fmt_date(user["last_login"]),
            "posts": stats["posts"],
            "comments": stats["comments"],
        }
        for key, value in values.items():
            self.labels[key].configure(text=str(value))


class MainFrame(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        top = ttk.Frame(self, padding=(12, 8))
        top.pack(fill="x")
        ttk.Label(top, text=f"Welcome, {app.user['name']}", font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(top, text="Log out", command=app.logout).pack(side="right")

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.home = HomeTab(self.notebook, app)
        self.mine = MyPostsTab(self.notebook, app)
        self.editor = PostEditor(self.notebook, app, on_saved=self.refresh_current)
        self.profile = ProfileTab(self.notebook, app)

        self.notebook.add(self.home, text="Home")
        self.notebook.add(self.mine, text="My Posts")
        self.notebook.add(self.editor, text="New Post")
        self.notebook.add(self.profile, text="Profile")
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self.refresh_current())
        self.refresh_current()

    def refresh_current(self):
        tab = self.nametowidget(self.notebook.select())
        if hasattr(tab, "refresh"):
            tab.refresh()


class LoginFrame(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=30)
        self.app = app
        ttk.Label(self, text="Blogging Platform", font=("Segoe UI", 20, "bold")).pack(pady=(10, 20))

        notebook = ttk.Notebook(self)
        notebook.pack(padx=20, pady=10)
        login, register = ttk.Frame(notebook, padding=20), ttk.Frame(notebook, padding=20)
        notebook.add(login, text="Log in")
        notebook.add(register, text="Register")

        self.email = self._field(login, 0, "Email")
        self.password = self._field(login, 1, "Password", show="*")
        ttk.Button(login, text="Log in", command=self.login).grid(row=2, column=1, sticky="e", pady=12)
        self.password.bind("<Return>", lambda _e: self.login())

        self.r_name = self._field(register, 0, "Name")
        self.r_email = self._field(register, 1, "Email")
        self.r_password = self._field(register, 2, "Password (min 6)", show="*")
        self.r_dob = self._field(register, 3, "Date of birth (YYYY-MM-DD, optional)")
        ttk.Button(register, text="Create account", command=self.register).grid(
            row=4, column=1, sticky="e", pady=12
        )

    @staticmethod
    def _field(parent, row, label, show=None):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 12))
        entry = ttk.Entry(parent, width=32, show=show)
        entry.grid(row=row, column=1, pady=5)
        return entry

    def login(self):
        email, password = self.email.get().strip(), self.password.get()
        if not email or not password:
            messagebox.showwarning("Missing details", "Enter your email and password.")
            return
        user = self.app.db.authenticate(email, password)
        if not user:
            messagebox.showerror("Login failed", "Invalid email or password.")
            return
        self.app.start_session(user["user_id"])

    def register(self):
        name = self.r_name.get().strip()
        email = self.r_email.get().strip()
        password = self.r_password.get()
        dob_text = self.r_dob.get().strip()

        if not name or not email or not password:
            messagebox.showwarning("Missing details", "Name, email and password are required.")
            return
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            messagebox.showerror("Invalid email", "Please enter a valid email address.")
            return
        if len(password) < 6:
            messagebox.showerror("Weak password", "Password must be at least 6 characters.")
            return
        dob = None
        if dob_text:
            try:
                dob = datetime.strptime(dob_text, "%Y-%m-%d").date()
            except ValueError:
                messagebox.showerror("Invalid date", "Use the format YYYY-MM-DD, e.g. 2004-08-21.")
                return

        try:
            user_id = self.app.db.create_user(name, email, password, dob)
        except mysql.connector.IntegrityError:
            messagebox.showerror("Email in use", "An account with this email already exists.")
            return
        self.app.start_session(user_id)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Blogging Platform")
        self.geometry("920x640")
        self.minsize(760, 520)
        self.db = Database(load_config())
        self.user = None
        self.frame = None
        self.show(LoginFrame(self, self))

    def show(self, frame):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = frame
        self.frame.pack(fill="both", expand=True)

    def start_session(self, user_id):
        self.user = self.db.fetch_one("SELECT * FROM Users WHERE user_id = %s", (user_id,))
        self.show(MainFrame(self, self))

    def logout(self):
        self.user = None
        self.show(LoginFrame(self, self))

    def report_callback_exception(self, exc, val, tb):
        """Show database/other errors in a dialog instead of failing silently."""
        if isinstance(val, mysql.connector.Error):
            messagebox.showerror("Database error", str(val))
        else:
            traceback.print_exception(exc, val, tb)
            messagebox.showerror("Unexpected error", str(val))


def main():
    app = App()
    try:
        app.db.check()
    except mysql.connector.Error as err:
        messagebox.showerror(
            "Cannot connect to MySQL",
            f"{err}\n\nCheck config.ini (copy it from config.example.ini), make sure the MySQL "
            "server is running and that schema.sql has been imported.",
        )
        app.destroy()
        sys.exit(1)
    app.mainloop()


if __name__ == "__main__":
    main()
