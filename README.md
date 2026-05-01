# CubeLog

A database-backed web application for logging and analyzing Rubik's cube solve times. Built with Flask, SQLAlchemy, and SQLite for the CS348 project.

## Features

- **Solve logging** - record solve times with puzzle type, penalty (none, +2, DNF), scramble, and notes
- **Sessions** - group solves into named practice sessions for organization and comparison
- **Report** - filter solves by puzzle, session, time range, and date range. Viewable stats incluude best, worst, average, Ao5, Ao12, per-puzzle breakdown, and daily averages

## Tech Stack

- **Backend** - Python, Flask
- **ORM** - Flask-SQLAlchemy
- **Database** - SQLite
- **Frontend** - Jinja2 templates, plain HTML/CSS

## Project Structure

```
app.py                  # Flask app, models, all routes
templates/
    base.html           # Shared layout, nav, styling
    home.html           # Solve logging + all solves table (Req 1)
    edit.html           # Edit a solve
    sessions.html       # Session management
    report.html         # Filtered report with stats (Req 2)
instance/
    cubing.db           # SQLite database (auto-created on first run)
```

## Setup

```bash
# Install dependencies
pip install flask flask-sqlalchemy

# Run the app (database is created automatically on first start)
flask --app app run --debug
```

The app creates the `puzzles` table with 7 standard puzzles on the first run - 3x3, 4x4, 2x2, Pyraminx, Megaminx, Skewb, Clock.

## Database Design

```
Puzzles(id (PK), name)
Sessions(id PK, name, puzzle_id (FK->puzzles.id), created_at)
Solves(id PK, time_seconds, penalty, scramble, notes, created_at, puzzle_id (FK->puzzles.id), session_id (FK->sessions.id))
```

Indexes on `solves`: `puzzle_id`, `session_id`, `created_at` - supporting the report filters and GROUP BY queries.

## Protection from SQL Injection

All user input is sanitized before reaching the database via explicit helper functions - `sanitize_int`, `sanitize_float`, `sanitize_str`, `sanitize_penalty`, `sanitize_date`. SQLAlchemy's ORM also implicitly uses prepared statements for all queries, so raw user input never gets run as SQL queries.

## Transactions and Concurrency

Two routes use explicit transactions via `db.session.begin()`:

- **Solve insert** (`/`) - ensures the solve row is written atomically, succeed all together or not at all
- **Session delete** (`/sessions/delete/<id>`) - setting respective solve references to null and deleting the session row must follow atomicity, succeed together or not at all

SQLite's default isolation is effectively serializable (file-level write lock). This is appropriate for a single-user application. 

## AI Usage

### Tools Used, Tasks Assisted
- Gemini: 
    - Explaining concepts like architectural structure, application set up/stack/api, default ACID properties, etc. 
    - Generating general code structure, initial boilerplate, such as with HTML/Jinja2 templates, styling, Flask API endpoints, SQLAlchemy models, querying, etc. 
    - Listing pros/cons of different imiplementation styles, informing development direction. 
    - Helping with general debugging, explaining error messages, and as a search tool for documentation or Q&A platforms (eg Stack Overflow).
- VS Code Copilot: 
    - Code completion, syntax errors, general implementation direction.

### Code Review: 
All changes were manually reviewed and tested to ensure correctness, alignment with my expectations, as well as with project requirements. I modified and refactored snippets to fit the overall structure of the application and to match the specific needs of a cubing time logger, with respect to solve logging, session management, and filtered reporting. 

### Documentation Cross-Reference: 
Explanations regarding things like SQLite isolation levels and SQLAlchemy transactions were verified against official documentation to ensure technical accuracy.