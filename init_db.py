"""
FlowTrack Database Initializer (Cloud PostgreSQL + Local SQLite3)
Initializes full relational schema for user accounts, sessions,
goals, habits, timetable slots, checks, and productivity state.
"""

import hashlib
import json
import sys
import db

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

DB_PATH = db.DB_PATH


def hash_password(password: str) -> str:
    """Hash password using SHA-256 with salt."""
    salt = "flowtrack_secure_salt_2026_"
    return hashlib.sha256((salt + password).encode('utf-8')).hexdigest()


def get_connection():
    return db.get_connection()


def init_database():
    target = db.DB_FILE_LABEL if db.IS_POSTGRES else DB_PATH
    print(f"Initializing FlowTrack {db.DB_BACKEND} database at: {target}")
    conn = get_connection()
    cursor = conn.cursor()

    id_pk = "SERIAL PRIMARY KEY" if db.IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"

    # 1. Users Table
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS users (
        id {id_pk},
        username TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        email TEXT,
        password_hash TEXT NOT NULL,
        password_plain TEXT,
        role TEXT DEFAULT 'Focus Champion',
        status TEXT DEFAULT 'Focus Champion',
        avatar TEXT DEFAULT '⚡',
        avatar_photo TEXT,
        logo_image TEXT,
        logo_icon TEXT DEFAULT '🌿',
        preferences TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_login TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_username_lower ON users (LOWER(username));")

    # 2. User State Table (fast full-state persistence)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS user_state (
        user_id INTEGER PRIMARY KEY,
        state_json TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 3. Auth Sessions Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 4. Daily Goals Table (relational mirror)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS goals (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        date_key TEXT NOT NULL,
        title TEXT NOT NULL,
        category TEXT DEFAULT 'Personal',
        priority TEXT DEFAULT 'Medium',
        time_str TEXT DEFAULT 'None',
        notes TEXT DEFAULT '',
        done INTEGER DEFAULT 0,
        skipped INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 5. Habits Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS habits (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        emoji TEXT DEFAULT '🎯',
        done_by_date TEXT DEFAULT '{}',
        target INTEGER DEFAULT 7,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 6. Timetable Slots Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS timetable_slots (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        day_name TEXT NOT NULL,
        slot_order INTEGER DEFAULT 0,
        time_str TEXT NOT NULL,
        task TEXT NOT NULL,
        category TEXT DEFAULT 'Study',
        details TEXT DEFAULT '',
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # 7. Timetable Checks Table
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS timetable_checks (
        id {id_pk},
        user_id INTEGER NOT NULL,
        check_key TEXT NOT NULL,
        status TEXT NOT NULL,
        completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, check_key),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    """)

    # Seed default user 'michal_masiak' if table does not have it
    cursor.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", ('michal_masiak',))
    existing = cursor.fetchone()

    if not existing:
        default_pwd = '13579'
        cursor.execute("""
        INSERT INTO users (
            username, name, email, password_hash, password_plain, role, status, avatar, logo_icon, preferences
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            'michal_masiak',
            'Michał Masiak',
            'michal.masiak@anywhere.co',
            hash_password(default_pwd),
            default_pwd,
            'Focus Champion',
            'Focus Champion',
            '⚡',
            '🌿',
            json.dumps({
                "timeFormat": "12",
                "checkSounds": True,
                "autoCheckPrompt": True
            })
        ))
        print("✓ Created default user account: michal_masiak (PIN: 13579)")

    conn.commit()
    conn.close()
    print(f"✓ FlowTrack {db.DB_BACKEND} database initialized successfully!")


if __name__ == '__main__':
    init_database()
