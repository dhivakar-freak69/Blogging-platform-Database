# Blogging Platform

A simple desktop blogging app built with **Python (Tkinter)** and **MySQL**.
There is no API and no backend server: the UI talks straight to the database.

## Features

- Register and log in (passwords stored as salted PBKDF2 hashes, never in plain text)
- Browse all posts, search by title/body, filter by category
- Create, edit and delete your own posts
- Categories and comma-separated tags (created automatically when new)
- Read posts and add comments
- Profile page with your post and comment counts

## Project structure

```
blogging-platform/
├── app.py                # the whole application (UI + database layer)
├── schema.sql            # database and table definitions
├── requirements.txt
├── config.example.ini    # copy to config.ini and edit
├── .gitignore
└── README.md
```

## Requirements

- Python 3.9+ (Tkinter ships with the standard Python installer on Windows and macOS)
  - Linux: `sudo apt install python3-tk`
- MySQL 8+ (or MariaDB) server running locally or remotely

## Setup

1. **Clone and install the dependency**

   ```bash
   git clone https://github.com/<your-username>/blogging-platform.git
   cd blogging-platform
   python -m venv .venv
   # Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Create the database**

   ```bash
   mysql -u root -p < schema.sql
   ```

   Or open `schema.sql` in MySQL Workbench and run it.

3. **Configure the connection**

   ```bash
   cp config.example.ini config.ini     # Windows: copy config.example.ini config.ini
   ```

   Edit `config.ini` with your MySQL user and password. You can also use the
   environment variables `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`.
   `config.ini` is git-ignored so your password is never uploaded.

4. **Run**

   ```bash
   python app.py
   ```

   Click **Register** to create your first account.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Access denied for user` | Wrong user/password in `config.ini` |
| `Can't connect to MySQL server` | MySQL service is not running, or wrong host/port |
| `Unknown database 'bloggingplatform'` | Run `schema.sql` first |
| `No module named tkinter` | Install it with your OS package manager (`python3-tk` on Linux) |
| `Authentication plugin 'caching_sha2_password'...` | Upgrade the connector: `pip install -U mysql-connector-python` |

## How it works

- `Database` in `app.py` opens a short-lived connection per operation, and uses one
  transaction when saving a post together with its category and tags.
- All SQL uses parameterized queries (`%s`), which protects against SQL injection.
- Foreign keys with `ON DELETE CASCADE` remove comments and tag links when a post or
  user is deleted.

## Ideas for next steps

- Pagination for long post lists
- Password change and profile editing
- Export posts to Markdown/PDF
