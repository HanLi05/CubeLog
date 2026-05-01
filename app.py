from flask import Flask, redirect, url_for, render_template, request, jsonify
import os
import click
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import Index, Integer, String, Float, DateTime, ForeignKey, func
from datetime import datetime


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(SECRET_KEY='dev')

    try:
        os.makedirs(app.instance_path)
    except OSError:
        pass

    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///cubing.db"

    class Base(DeclarativeBase):
        pass

    db = SQLAlchemy(model_class=Base)
    db.init_app(app)

    # --- Input sanitization helpers ---
    # Explicit sanity checks on all user-supplied input as an extra layer of protection.
    # SQLAlchemy ORM already uses prepared statements for all queries, which sends the
    # query structure separate from raw input, so that malicious inputs cannot break out
    # of the data context and be executed as SQL. These helpers add type validation and
    # length capping on top of that.
 
    def sanitize_float(value, min_val=0.0):
        """Return a float >= min_val, or None if invalid."""
        try:
            f = float(value)
            return f if f >= min_val else None
        except (ValueError, TypeError):
            return None
 
    def sanitize_int(value):
        """Return a positive integer, or None if invalid."""
        try:
            i = int(value)
            return i if i > 0 else None
        except (ValueError, TypeError):
            return None
 
    def sanitize_str(value, max_length=300):
        """Strip whitespace and truncate to max_length. Returns None if empty."""
        if not value:
            return None
        return str(value).strip()[:max_length]
 
    def sanitize_penalty(value):
        """Only allow known penalty values."""
        return value if value in ('none', '+2', 'dnf') else 'none'
 
    def sanitize_date(value):
        """Parse a YYYY-MM-DD date string, return datetime or None."""
        try:
            return datetime.strptime(value.strip(), '%Y-%m-%d')
        except (ValueError, AttributeError):
            return None

    # --- Models ---

    class Puzzle(db.Model):
        __tablename__ = 'puzzles'
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
        solves: Mapped[list['Solve']] = db.relationship('Solve', back_populates='puzzle')
        sessions: Mapped[list['Session']] = db.relationship('Session', back_populates='puzzle')

    class Session(db.Model):
        __tablename__ = 'sessions'
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        name: Mapped[str] = mapped_column(String(100), nullable=False)
        puzzle_id: Mapped[int] = mapped_column(ForeignKey('puzzles.id'), nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
        puzzle: Mapped['Puzzle'] = db.relationship('Puzzle', back_populates='sessions')
        solves: Mapped[list['Solve']] = db.relationship('Solve', back_populates='session')

    class Solve(db.Model):
        __tablename__ = 'solves'
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        time_seconds: Mapped[float] = mapped_column(Float, nullable=False)
        penalty: Mapped[str] = mapped_column(String(10), default='none')  # 'none', '+2', 'dnf'
        scramble: Mapped[str] = mapped_column(String(200), nullable=True)
        notes: Mapped[str] = mapped_column(String(300), nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
        puzzle_id: Mapped[int] = mapped_column(ForeignKey('puzzles.id'), nullable=False)
        session_id: Mapped[int] = mapped_column(ForeignKey('sessions.id'), nullable=True)
        puzzle: Mapped['Puzzle'] = db.relationship('Puzzle', back_populates='solves')
        session: Mapped['Session'] = db.relationship('Session', back_populates='solves')

        # --- Indexes on Solves ---
        # ix_solves_puzzle_id - speeds up report filter WHERE puzzle_id = ? and the per-puzzle 
        #                       GROUP BY query in /report
        # ix_solves_session_id - speeds up report filter WHERE session_id = ?, the per-session
        #                        GROUP BY query in /report, 
        #                        and the session management page showing solves per session
        # ix_solves_created_at - speeds up date-range filters WHERE created_at >= ? AND created_at <= ?
        #                        and the day-by-day GROUP BY date query
        __table_args__ = (
            Index('ix_solves_puzzle_id', 'puzzle_id'),
            Index('ix_solves_session_id', 'session_id'),
            Index('ix_solves_created_at', 'created_at'),
        )

    # --- Auto-create tables and seed on startup ---
    with app.app_context():
        db.create_all()
        if not db.session.execute(db.select(Puzzle)).scalars().first():
            for name in ["3x3", "4x4", "2x2", "Pyraminx", "Megaminx", "Skewb", "Clock"]:
                db.session.add(Puzzle(name=name))
            db.session.commit()

    # --- Helpers ---

    def compute_stats(solves):
        """Given a list of Solve objects, return a stats dict."""
        valid_times = [s.time_seconds for s in solves if s.penalty != 'dnf']
        dnf_count = sum(1 for s in solves if s.penalty == 'dnf')
        plus2_count = sum(1 for s in solves if s.penalty == '+2')
        stats = {
            'count': len(solves),
            'best': min(valid_times) if valid_times else None,
            'worst': max(valid_times) if valid_times else None,
            'average': sum(valid_times) / len(valid_times) if valid_times else None,
            'dnf_count': dnf_count,
            'plus2_count': plus2_count,
            'ao5': None,
            'ao12': None,
        }
        if len(valid_times) >= 5:
            stats['ao5'] = sum(sorted(valid_times[:5])[1:-1]) / 3
        if len(valid_times) >= 12:
            stats['ao12'] = sum(sorted(valid_times[:12])[1:-1]) / 10
        return stats

    # --- CLI Commands ---

    @click.command('init-db')
    def init_db_command():
        with app.app_context():
            db.create_all()
            if not db.session.execute(db.select(Puzzle)).scalars().first():
                for name in ['3x3', '4x4', '2x2', 'Pyraminx', 'Megaminx', 'Skewb', 'Clock']:
                    db.session.add(Puzzle(name=name))
                db.session.commit()
            click.echo('Database initialized with puzzle types.')

    app.cli.add_command(init_db_command)

    # --- Req 1: Solve management (insert, update, delete) ---

    @app.route('/', methods=['GET', 'POST'])
    def home():
        puzzles = db.session.execute(db.select(Puzzle).order_by(Puzzle.name)).scalars().all()
        sessions = db.session.execute(db.select(Session).order_by(Session.name)).scalars().all()

        if request.method == 'POST':
            # Sanitize all inputs before touching the DB
            time_val = sanitize_float(request.form.get('time_seconds', ''))
            puzzle_id = sanitize_int(request.form.get('puzzle_id'))
            session_id = sanitize_int(request.form.get('session_id'))
            penalty = sanitize_penalty(request.form.get('penalty', 'none'))
            scramble = sanitize_str(request.form.get('scramble'), max_length=200)
            notes = sanitize_str(request.form.get('notes'), max_length=300) 

            if time_val is None or puzzle_id is None:
                solves = db.session.execute(db.select(Solve).order_by(Solve.created_at.desc())).scalars().all()
                return render_template('home.html', puzzles=puzzles, sessions=sessions, solves=solves, error="Invalid input: time and puzzle are required.")

            # solve = Solve(
            #     time_seconds=time_val,
            #     penalty=penalty,
            #     scramble=scramble,
            #     notes=notes,
            #     puzzle_id=int(puzzle_id),
            #     session_id=int(session_id) if session_id else None,
            # )
            # db.session.add(solve)
            # db.session.commit()

            # Use explicit transaction block to enforce atomicity - commit on success, rollback on exception
            # For hypothetical multi-user, begin() block ensures write lock is held for shortest time possible
            # just around the insert operation, rather than the entire request handling
            with db.session.begin():
                solve = Solve(
                    time_seconds=time_val,
                    penalty=penalty,
                    scramble=scramble,
                    notes=notes,
                    puzzle_id=puzzle_id,
                    session_id=session_id,
                )
                db.session.add(solve)
            return redirect(url_for('home'))

        solves = db.session.execute(
            db.select(Solve).order_by(Solve.created_at.desc())
        ).scalars().all()
        return render_template('home.html', puzzles=puzzles, sessions=sessions, solves=solves)

    @app.route('/edit/<int:solve_id>', methods=['GET', 'POST'])
    def edit_solve(solve_id):
        solve = db.session.get(Solve, solve_id)
        if solve is None:
            return redirect(url_for('home'))
        puzzles = db.session.execute(db.select(Puzzle).order_by(Puzzle.name)).scalars().all()
        sessions = db.session.execute(db.select(Session).order_by(Session.name)).scalars().all()

        if request.method == 'POST':
            # Sanitize all inputs before touching the DB
            time_val = sanitize_float(request.form.get('time_seconds', ''))
            puzzle_id = sanitize_int(request.form.get('puzzle_id'))
            penalty = sanitize_penalty(request.form.get('penalty', 'none'))
            scramble = sanitize_str(request.form.get('scramble'), max_length=200)
            notes = sanitize_str(request.form.get('notes'), max_length=300)
            session_id = sanitize_int(request.form.get('session_id'))
 
            if time_val is None or puzzle_id is None:
                return render_template('edit.html', solve=solve, puzzles=puzzles, sessions=sessions, error="Invalid input: time and puzzle are required.")
 
            solve.time_seconds = time_val
            solve.penalty = penalty
            solve.scramble = scramble
            solve.notes = notes
            solve.puzzle_id = puzzle_id
            solve.session_id = session_id
            db.session.commit()
            return redirect(url_for('home'))
 
        return render_template('edit.html', solve=solve, puzzles=puzzles, sessions=sessions)

    @app.route('/delete/<int:solve_id>', methods=['POST'])
    def delete_solve(solve_id):
        solve = db.session.get(Solve, solve_id)
        if solve:
            db.session.delete(solve)
            db.session.commit()
        return redirect(url_for('home'))

    # Session management (insert, delete)

    @app.route('/sessions', methods=['GET', 'POST'])
    def manage_sessions():
        puzzles = db.session.execute(db.select(Puzzle).order_by(Puzzle.name)).scalars().all()

        if request.method == 'POST':
            name = sanitize_str(request.form.get('name'), max_length=100)
            puzzle_id = sanitize_int(request.form.get('puzzle_id'))
            if name and puzzle_id:
                db.session.add(Session(name=name, puzzle_id=int(puzzle_id)))
                db.session.commit()
            return redirect(url_for('manage_sessions'))

        # Solve count per session via GROUP BY
        session_counts = dict(
            db.session.execute(
                db.select(Solve.session_id, func.count(Solve.id))
                .where(Solve.session_id.isnot(None))
                .group_by(Solve.session_id)
            ).all()
        )
        sessions = db.session.execute(db.select(Session).order_by(Session.created_at.desc())).scalars().all()
        return render_template('sessions.html', puzzles=puzzles, sessions=sessions, session_counts=session_counts)

    @app.route('/sessions/delete/<int:session_id>', methods=['POST'])
    def delete_session(session_id):
        sess = db.session.get(Session, session_id)
        if sess:
            # Use explicit transaction block to enforce atomicity - commit on success, rollback on exception
            # For hypothetical multi-user, begin() block ensures write lock is held for shortest time possible
            # just around the insert operation, rather than the entire request handling
            with db.session.begin():
                for solve in sess.solves:
                    solve.session_id = None
                db.session.delete(sess)
            # db.session.commit()
        return redirect(url_for('manage_sessions'))

    # --- Req 2: General report with filters --- 

    @app.route('/report', methods=['GET', 'POST'])
    def report():
        puzzles = db.session.execute(db.select(Puzzle).order_by(Puzzle.name)).scalars().all()
        sessions = db.session.execute(db.select(Session).order_by(Session.name)).scalars().all()
        solves = []
        stats = None
        per_puzzle_rows = []
        per_session_rows = []
        daily_rows = []
        filters = {}

        if request.method == 'POST':
            # Sanitize filter inputs
            puzzle_id = sanitize_int(request.form.get('puzzle_id'))
            session_id = sanitize_int(request.form.get('session_id'))
            min_time = sanitize_float(request.form.get('min_time', ''))
            max_time = sanitize_float(request.form.get('max_time', ''))
            date_from = sanitize_date(request.form.get('date_from', ''))
            date_to = sanitize_date(request.form.get('date_to', ''))
            filters = request.form

            conditions = []
            if puzzle_id:
                conditions.append(Solve.puzzle_id == int(puzzle_id))
            if min_time:
                conditions.append(Solve.time_seconds >= float(min_time))
            if max_time:
                conditions.append(Solve.time_seconds <= float(max_time))
            if date_from:
                conditions.append(Solve.created_at >= datetime.strptime(date_from, '%Y-%m-%d'))
            if date_to:
                conditions.append(Solve.created_at <= datetime.strptime(date_to, '%Y-%m-%d'))
            if session_id:
                conditions.append(Solve.session_id == int(session_id))

            query = db.select(Solve)
            for c in conditions:
                query = query.where(c)
            solves = db.session.execute(query.order_by(Solve.created_at.desc())).scalars().all()

            if solves:
                stats = compute_stats(solves)

                # Per puzzle
                if not puzzle_id:
                    per_puzzle_query = (
                        db.select(
                            Puzzle.name,
                            func.count(Solve.id).label('total'),
                            func.min(Solve.time_seconds).label('best'),
                            func.avg(Solve.time_seconds).label('avg'),
                            func.sum(db.cast(Solve.penalty == 'dnf', Integer)).label('dnfs')
                        )
                        .join(Puzzle, Solve.puzzle_id == Puzzle.id)
                        .group_by(Solve.puzzle_id, Puzzle.name)
                        .order_by(Puzzle.name)
                    )
                    for c in conditions:
                        per_puzzle_query = per_puzzle_query.where(c)
                    per_puzzle_rows = db.session.execute(per_puzzle_query).all()

                # Per session
                if not session_id:
                    per_session_query = (
                        db.select(
                            Session.name,
                            func.count(Solve.id).label('total'),
                            func.min(Solve.time_seconds).label('best'),
                            func.avg(Solve.time_seconds).label('avg'),
                            func.sum(db.cast(Solve.penalty == 'dnf', Integer)).label('dnfs')
                        )
                        .join(Session, Solve.session_id == Session.id)
                        .group_by(Solve.session_id, Session.name)
                        .order_by(Session.created_at.desc())
                    )
                    for c in conditions:
                        per_session_query = per_session_query.where(c)
                    per_session_rows = db.session.execute(per_session_query).all()
        
                # Daily aggregates
                daily_query = (
                    db.select(
                        func.date(Solve.created_at).label('day'),
                        func.count(Solve.id).label('total'),
                        func.avg(Solve.time_seconds).label('avg'),
                        func.min(Solve.time_seconds).label('best'),
                    )
                    .where(Solve.penalty != 'dnf')
                    .group_by(func.date(Solve.created_at))
                    .order_by(func.date(Solve.created_at))
                )
                for c in conditions:
                    daily_query = daily_query.where(c)
                daily_rows = db.session.execute(daily_query).all()

        return render_template(
            'report.html',
            puzzles=puzzles,
            sessions=sessions,
            solves=solves,
            stats=stats,
            per_puzzle_rows=per_puzzle_rows,
            per_session_rows=per_session_rows,
            daily_rows=daily_rows,
            filters=filters,
        )

    @app.route('/api/save_solve', methods=['POST'])
    def api_save_solve():
        data = request.get_json()
        if not data:
            return jsonify({'ok': False, 'error': 'No data provided'}), 400
 
        time_val = sanitize_float(data.get('time_seconds'))
        puzzle_id = sanitize_int(data.get('puzzle_id'))
        penalty = sanitize_penalty(data.get('penalty', 'none'))
        scramble = sanitize_str(data.get('scramble'), max_length=200)
        notes = sanitize_str(data.get('notes'), max_length=300)
        session_id = sanitize_int(data.get('session_id'))
 
        if time_val is None or puzzle_id is None:
            return jsonify({'ok': False, 'error': 'Invalid time or puzzle'}), 400
 
        try:
            # Use explicit transaction block to enforce atomicity - commit on success, rollback on exception
            # For hypothetical multi-user, begin() block ensures write lock is held for shortest time possible
            # just around the insert operation, rather than the entire request handling
            with db.session.begin():
                solve = Solve(
                    time_seconds=time_val,
                    penalty=penalty,
                    scramble=scramble,
                    notes=notes,
                    puzzle_id=puzzle_id,
                    session_id=session_id,
                )
                db.session.add(solve)
            # db.session.commit()
            return jsonify({'ok': True, 'id': solve.id})
        except Exception as e:
            db.session.rollback()
            return jsonify({'ok': False, 'error': str(e)}), 400

    return app

if __name__ == "__main__":
    app = create_app()
    app.run(debug=True)