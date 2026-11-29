#!/usr/bin/env python3
"""
FlowTrack Web & Database API Server
Supports Cloud PostgreSQL (via DATABASE_URL) with automatic fallback
to Local SQLite3 (flowtrack.db). Serves static files and REST API.
"""

import os
import sys
import json
import hashlib
import secrets
import mimetypes
import queue
import threading
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import db

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

BASE_DIR = db.BASE_DIR
DB_PATH = db.DB_PATH
HOST = os.environ.get('HOST', '0.0.0.0')
PORT = int(os.environ.get('PORT', 5000))

SALT = "flowtrack_secure_salt_2026_"


def hash_password(password: str) -> str:
    return hashlib.sha256((SALT + str(password).strip()).encode('utf-8')).hexdigest()


def get_db():
    return db.get_connection()


def init_db_if_needed():

# ── REAL-TIME CROSS-DEVICE SYNC PUB/SUB HUB ─────────────────────────────────
_SYNC_LOCK = threading.Lock()
_USER_SUBSCRIBERS = {}  # user_id -> list[queue.Queue]


def subscribe_user(user_id: int) -> queue.Queue:
    q = queue.Queue(maxsize=32)
    with _SYNC_LOCK:
        _USER_SUBSCRIBERS.setdefault(user_id, []).append(q)
    return q


def unsubscribe_user(user_id: int, q: queue.Queue):
    with _SYNC_LOCK:
        subs = _USER_SUBSCRIBERS.get(user_id)
        if not subs:
            return
        if q in subs:
            subs.remove(q)
        if not subs:
            _USER_SUBSCRIBERS.pop(user_id, None)


def publish_user_event(user_id: int, event_name: str, payload: dict):
    with _SYNC_LOCK:
        subs = list(_USER_SUBSCRIBERS.get(user_id, []))
    msg = json.dumps({"event": event_name, **payload}, ensure_ascii=False, default=str)
    for q in subs:
        try:
            q.put_nowait(msg)
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass:
    import init_db
    init_db.init_database()


init_db_if_needed()

# ── REAL-TIME CROSS-DEVICE SYNC PUB/SUB HUB ─────────────────────────────────
_SYNC_LOCK = threading.Lock()
_USER_SUBSCRIBERS = {}  # user_id -> list[queue.Queue]


def subscribe_user(user_id: int) -> queue.Queue:
    q = queue.Queue(maxsize=32)
    with _SYNC_LOCK:
        _USER_SUBSCRIBERS.setdefault(user_id, []).append(q)
    return q


def unsubscribe_user(user_id: int, q: queue.Queue):
    with _SYNC_LOCK:
        subs = _USER_SUBSCRIBERS.get(user_id)
        if not subs:
            return
        if q in subs:
            subs.remove(q)
        if not subs:
            _USER_SUBSCRIBERS.pop(user_id, None)


def publish_user_event(user_id: int, event_name: str, payload: dict):
    with _SYNC_LOCK:
        subs = list(_USER_SUBSCRIBERS.get(user_id, []))
    msg = json.dumps({"event": event_name, **payload}, ensure_ascii=False, default=str)
    for q in subs:
        try:
            q.put_nowait(msg)
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass


def sync_relational_tables(cur, user_id: int, state_data: dict):
    """Mirror state_json collections into normalized relational tables."""
    # 1. Goals
    goals_map = state_data.get('goals') or {}
    if isinstance(goals_map, dict):
        cur.execute("DELETE FROM goals WHERE user_id = ?", (user_id,))
        for date_key, items in goals_map.items():
            if not isinstance(items, list):
                continue
            for idx, g in enumerate(items):
                if not isinstance(g, dict):
                    continue
                raw_gid = str(g.get('id') or f"{date_key}_{idx}")
                gid = f"{user_id}:{raw_gid}"
                cur.execute("""
                    INSERT INTO goals (id, user_id, date_key, title, category, priority, time_str, notes, done, skipped)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        date_key = excluded.date_key,
                        title = excluded.title,
                        category = excluded.category,
                        priority = excluded.priority,
                        time_str = excluded.time_str,
                        notes = excluded.notes,
                        done = excluded.done,
                        skipped = excluded.skipped
                """, (
                    gid,
                    user_id,
                    str(date_key),
                    str(g.get('title') or ''),
                    str(g.get('category') or 'Personal'),
                    str(g.get('priority') or 'Medium'),
                    str(g.get('time') or 'None'),
                    str(g.get('notes') or ''),
                    1 if g.get('done') else 0,
                    1 if g.get('skipped') else 0,
                ))

    # 2. Habits
    habits_list = state_data.get('habits') or []
    if isinstance(habits_list, list):
        cur.execute("DELETE FROM habits WHERE user_id = ?", (user_id,))
        for idx, h in enumerate(habits_list):
            if not isinstance(h, dict):
                continue
            raw_hid = str(h.get('id') or f"h_{idx}")
            hid = f"{user_id}:{raw_hid}"
            done_json = json.dumps(h.get('doneByDate') or {}, ensure_ascii=False)
            cur.execute("""
                INSERT INTO habits (id, user_id, name, emoji, done_by_date, target)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    emoji = excluded.emoji,
                    done_by_date = excluded.done_by_date,
                    target = excluded.target
            """, (
                hid,
                user_id,
                str(h.get('name') or ''),
                str(h.get('emoji') or '🎯'),
                done_json,
                int(h.get('target') or 7),
            ))

    # 3. Timetable Slots
    tt_map = state_data.get('timetable') or {}
    if isinstance(tt_map, dict):
        cur.execute("DELETE FROM timetable_slots WHERE user_id = ?", (user_id,))
        for day_name, slots in tt_map.items():
            if not isinstance(slots, list):
                continue
            for idx, s in enumerate(slots):
                if not isinstance(s, dict):
                    continue
                raw_sid = str(s.get('id') or f"{day_name}_{idx}")
                sid = f"{user_id}:{raw_sid}"
                cur.execute("""
                    INSERT INTO timetable_slots (id, user_id, day_name, slot_order, time_str, task, category, details)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        day_name = excluded.day_name,
                        slot_order = excluded.slot_order,
                        time_str = excluded.time_str,
                        task = excluded.task,
                        category = excluded.category,
                        details = excluded.details
                """, (
                    sid,
                    user_id,
                    str(day_name),
                    idx,
                    str(s.get('time') or ''),
                    str(s.get('task') or ''),
                    str(s.get('category') or 'Study'),
                    str(s.get('details') or ''),
                ))

    # 4. Timetable Checks
    tt_checks = state_data.get('timetableChecks') or {}
    if isinstance(tt_checks, dict):
        cur.execute("DELETE FROM timetable_checks WHERE user_id = ?", (user_id,))
        for check_key, val in tt_checks.items():
            if not val:
                continue
            status = 'done' if val is True else str(val)
            cur.execute("""
                INSERT INTO timetable_checks (user_id, check_key, status)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, check_key) DO UPDATE SET
                    status = excluded.status,
                    completed_at = CURRENT_TIMESTAMP
            """, (user_id, str(check_key), status))


class FlowTrackRequestHandler(BaseHTTPRequestHandler):
    def send_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Requested-With, X-Session-Token')

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_cors_headers()
        self.end_headers()

    def send_json(self, status_code: int, data: dict):
        body = json.dumps(data, ensure_ascii=False, default=str).encode('utf-8')
        self.send_response(status_code)
        self.send_cors_headers()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        content_len = int(self.headers.get('Content-Length', 0))
        if content_len <= 0:
            return {}
        raw = self.rfile.read(content_len).decode('utf-8')
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def get_auth_user(self, query_token=None):
        token = self.headers.get('X-Session-Token') or self.headers.get('Authorization') or query_token
        if not token:
            return None
        if token.startswith('Bearer '):
            token = token[7:].strip()
        conn = get_db()
        cur = conn.cursor()
        cur.execute("""
            SELECT u.* FROM users u
            JOIN sessions s ON u.id = s.user_id
            WHERE s.token = ?
        """, (token,))
        row = cur.fetchone()
        conn.close()
        return dict(row) if row else None

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # ── API ENDPOINTS ──
        if path == '/api/db/status':
            conn = get_db()
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) AS cnt FROM users")
            user_count = cur.fetchone()['cnt']
            cur.execute("SELECT COUNT(*) AS cnt FROM user_state")
            state_count = cur.fetchone()['cnt']
            cur.execute("SELECT COUNT(*) AS cnt FROM goals")
            goals_count = cur.fetchone()['cnt']
            cur.execute("SELECT COUNT(*) AS cnt FROM habits")
            habits_count = cur.fetchone()['cnt']
            conn.close()
            self.send_json(200, {
                "status": "connected",
                "database": db.DB_BACKEND,
                "db_file": db.DB_FILE_LABEL,
                "db_path": "PostgreSQL (DATABASE_URL)" if db.IS_POSTGRES else DB_PATH,
                "users_count": user_count,
                "states_saved": state_count,
                "goals_count": goals_count,
                "habits_count": habits_count,
                "timestamp": datetime.now().isoformat()
            })
            return

        if path == '/api/users':
            conn = get_db()
            cur = conn.cursor()
            cur.execute("""
                SELECT id, username, name, email, role, status, avatar,
                       (avatar_photo IS NOT NULL AND length(avatar_photo) > 0) AS has_custom_dp,
                       created_at, last_login
                FROM users ORDER BY id ASC
            """)
            users = [dict(r) for r in cur.fetchall()]
            conn.close()
            self.send_json(200, {"users": users})
            return

        if path == '/api/user/profile':
            user = self.get_auth_user()
            if not user:
                qs = parse_qs(parsed.query)
                username = qs.get('username', [None])[0]
                if username:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (username,))
                    row = cur.fetchone()
                    conn.close()
                    if row:
                        user = dict(row)
            if not user:
                self.send_json(401, {"error": "Unauthorized or user not found"})
                return

            prefs = {}
            if user.get('preferences'):
                try:
                    prefs = json.loads(user['preferences'])
                except Exception:
                    pass

            safe_user = {
                "id": user["id"],
                "username": user["username"],
                "name": user["name"],
                "email": user["email"],
                "role": user["role"],
                "status": user["status"],
                "avatar": user["avatar"],
                "avatarPhoto": user["avatar_photo"],
                "logoImage": user["logo_image"],
                "logoIcon": user["logo_icon"],
                "preferences": prefs,
                "createdAt": user["created_at"],
                "lastLogin": user["last_login"]
            }
            self.send_json(200, {"user": safe_user})
            return

        if path == '/api/user/stream':
            qs = parse_qs(parsed.query)
            q_token = qs.get('token', [None])[0]
            user = self.get_auth_user(query_token=q_token)
            if not user:
                self.send_json(401, {"error": "Unauthorized"})
                return

            self.send_response(200)
            self.send_cors_headers()
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache, no-transform')
            self.send_header('Connection', 'keep-alive')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()

            sub_q = subscribe_user(user['id'])
            try:
                self.wfile.write(b'event: connected\ndata: {"ok":true}\n\n')
                self.wfile.flush()
                while True:
                    try:
                        payload = sub_q.get(timeout=20)
                        frame = f"event: state_updated\ndata: {payload}\n\n".encode('utf-8')
                        self.wfile.write(frame)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b': keepalive\n\n')
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                unsubscribe_user(user['id'], sub_q)
            return

        if path == '/api/user/state':
            qs = parse_qs(parsed.query)
            since = qs.get('since', [None])[0]
            user = self.get_auth_user()
            if not user:
                username = qs.get('username', [None])[0]
                if username:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (username,))
                    r = cur.fetchone()
                    conn.close()
                    if r:
                        user = {"id": r["id"]}
            if not user:
                self.send_json(401, {"error": "Unauthorized"})
                return

            conn = get_db()
            cur = conn.cursor()
            cur.execute("SELECT state_json, updated_at FROM user_state WHERE user_id = ?", (user["id"],))
            row = cur.fetchone()
            conn.close()
            if row:
                updated_at_str = str(row["updated_at"]) if row["updated_at"] is not None else ""
                if since and updated_at_str and since == updated_at_str:
                    self.send_json(200, {"unchanged": True, "updated_at": updated_at_str})
                    return
                try:
                    state_obj = json.loads(row["state_json"])
                    self.send_json(200, {"state": state_obj, "updated_at": updated_at_str})
                except Exception:
                    self.send_json(200, {"state": None})
            else:
                self.send_json(200, {"state": None})
            return

        # ── STATIC FILE SERVING ──
        clean_path = path.lstrip('/')
        if not clean_path or clean_path == '/':
            clean_path = 'index.html'

        file_path = os.path.join(BASE_DIR, clean_path)
        if not os.path.isfile(file_path):
            self.send_response(404)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'404 Not Found')
            return

        mime_type, _ = mimetypes.guess_type(file_path)
        if not mime_type:
            if file_path.endswith('.css'):
                mime_type = 'text/css'
            elif file_path.endswith('.js'):
                mime_type = 'application/javascript'
            elif file_path.endswith('.json'):
                mime_type = 'application/json'
            elif file_path.endswith('.svg'):
                mime_type = 'image/svg+xml'
            else:
                mime_type = 'application/octet-stream'

        try:
            with open(file_path, 'rb') as f:
                content = f.read()
            self.send_response(200)
            self.send_cors_headers()
            self.send_header('Content-Type', mime_type)
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except Exception as e:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(f'Server Error: {str(e)}'.encode('utf-8'))

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = self.read_json_body()

        # ── 1. REGISTER USER ──
        if path == '/api/register':
            raw_username = body.get('username', '').strip().lstrip('@')
            name = body.get('name', '').strip()
            password = str(body.get('password', '')).strip()
            email = body.get('email', f"{raw_username.lower()}@flowtrack.local").strip()

            if not raw_username:
                self.send_json(400, {"error": "Username is required"})
                return
            if not password:
                self.send_json(400, {"error": "Password is required"})
                return
            if not name:
                name = raw_username.capitalize()

            pwd_hash = hash_password(password)
            avatar = body.get('avatar', '🌱')

            conn = get_db()
            cur = conn.cursor()
            try:
                cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (raw_username,))
                if cur.fetchone():
                    self.send_json(409, {"error": f"Username @{raw_username} is already taken in the database"})
                    return

                user_id = db.insert_returning_id(cur, """
                    INSERT INTO users (username, name, email, password_hash, password_plain, avatar, role, status)
                    VALUES (?, ?, ?, ?, ?, ?, 'Focus Champion', 'Focus Champion')
                """, (raw_username, name, email, pwd_hash, password, avatar))

                token = secrets.token_hex(24)
                cur.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user_id))
                conn.commit()

                user_data = {
                    "id": user_id,
                    "username": raw_username,
                    "name": name,
                    "email": email,
                    "avatar": avatar,
                    "avatarPhoto": None,
                    "logoImage": None,
                    "logoIcon": "🌿",
                    "role": "Focus Champion",
                    "status": "Focus Champion"
                }
                self.send_json(201, {
                    "success": True,
                    "message": f"User @{raw_username} successfully created in {db.DB_BACKEND} database!",
                    "user": user_data,
                    "token": token
                })
            except db.IntegrityError:
                conn.rollback()
                self.send_json(409, {"error": f"Username @{raw_username} is already taken in the database"})
            finally:
                conn.close()
            return

        # ── 2. LOGIN USER ──
        if path == '/api/login':
            username = body.get('username', '').strip().lstrip('@')
            password = str(body.get('password', '')).strip()

            if not username or not password:
                self.send_json(400, {"error": "Username and password are required"})
                return

            conn = get_db()
            cur = conn.cursor()
            cur.execute("""
                SELECT * FROM users
                WHERE LOWER(username) = LOWER(?)
                   OR LOWER(name) = LOWER(?)
            """, (username, username))
            user = cur.fetchone()

            if not user:
                conn.close()
                self.send_json(401, {"error": "User not found in database. Please register an account."})
                return

            user = dict(user)
            expected_hash = hash_password(password)

            if user['password_hash'] != expected_hash and user.get('password_plain') != password:
                conn.close()
                self.send_json(401, {"error": "Invalid password or PIN. Please try again."})
                return

            token = secrets.token_hex(24)
            cur.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user['id']))
            cur.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?", (user['id'],))
            conn.commit()
            conn.close()

            prefs = {}
            if user.get('preferences'):
                try:
                    prefs = json.loads(user['preferences'])
                except Exception:
                    pass

            safe_user = {
                "id": user["id"],
                "username": user["username"],
                "name": user["name"],
                "email": user["email"],
                "role": user["role"],
                "status": user["status"],
                "avatar": user["avatar"],
                "avatarPhoto": user["avatar_photo"],
                "logoImage": user["logo_image"],
                "logoIcon": user["logo_icon"],
                "preferences": prefs
            }
            self.send_json(200, {
                "success": True,
                "message": f"Authenticated successfully from {db.DB_BACKEND} database!",
                "user": safe_user,
                "token": token
            })
            return

        # ── 3. UPDATE USER PROFILE (NAME, DP, LOGO, ETC.) ──
        if path == '/api/user/profile':
            user = self.get_auth_user()
            if not user:
                uname = body.get('username')
                if uname:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname.lstrip('@'),))
                    r = cur.fetchone()
                    conn.close()
                    if r:
                        user = dict(r)
            if not user:
                self.send_json(401, {"error": "Unauthorized"})
                return

            conn = get_db()
            cur = conn.cursor()

            name = body.get('name', user['name'])
            email = body.get('email', user['email'])
            role = body.get('role', user['role'])
            avatar = body.get('avatar', user['avatar'])
            avatar_photo = body.get('avatarPhoto', user.get('avatar_photo'))
            logo_image = body.get('logoImage', user.get('logo_image'))
            logo_icon = body.get('logoIcon', user.get('logo_icon'))
            prefs = body.get('preferences')
            prefs_json = json.dumps(prefs) if prefs is not None else user.get('preferences')

            cur.execute("""
                UPDATE users SET
                    name = ?,
                    email = ?,
                    role = ?,
                    avatar = ?,
                    avatar_photo = ?,
                    logo_image = ?,
                    logo_icon = ?,
                    preferences = ?
                WHERE id = ?
            """, (name, email, role, avatar, avatar_photo, logo_image, logo_icon, prefs_json, user['id']))
            conn.commit()
            conn.close()

            self.send_json(200, {
                "success": True,
                "message": f"Profile and custom DP stored into {db.DB_BACKEND} database successfully!"
            })
            return

        # ── 4. UPDATE SECURITY PIN / PASSWORD ──
        if path == '/api/user/pin':
            user = self.get_auth_user()
            if not user:
                uname = body.get('username')
                if uname:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (uname.lstrip('@'),))
                    r = cur.fetchone()
                    conn.close()
                    if r:
                        user = dict(r)
            if not user:
                self.send_json(401, {"error": "Unauthorized"})
                return

            new_pin = str(body.get('newPin', '')).strip()
            if not new_pin:
                self.send_json(400, {"error": "New PIN/Password cannot be empty"})
                return

            pwd_hash = hash_password(new_pin)
            conn = get_db()
            cur = conn.cursor()
            cur.execute("UPDATE users SET password_hash = ?, password_plain = ? WHERE id = ?", (pwd_hash, new_pin, user['id']))
            conn.commit()
            conn.close()
            self.send_json(200, {"success": True, "message": f"PIN updated in {db.DB_BACKEND} database!"})
            return

        # ── 5. SAVE USER STATE (GOALS, TIMETABLE, HABITS, CHECKS) ──
        if path == '/api/user/state':
            user = self.get_auth_user()
            if not user:
                uname = body.get('username')
                if uname:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (uname.lstrip('@'),))
                    r = cur.fetchone()
                    conn.close()
                    if r:
                        user = {"id": r["id"]}
            if not user:
                self.send_json(401, {"error": "Unauthorized"})
                return

            state_data = body.get('state')
            if not state_data:
                self.send_json(400, {"error": "State data missing"})
                return

            state_json = json.dumps(state_data, ensure_ascii=False)
            conn = get_db()
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO user_state (user_id, state_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = CURRENT_TIMESTAMP
            """, (user['id'], state_json))
            sync_relational_tables(cur, user['id'], state_data)
            conn.commit()
            cur.execute("SELECT updated_at FROM user_state WHERE user_id = ?", (user['id'],))
            ver_row = cur.fetchone()
            updated_at_str = str(ver_row['updated_at']) if ver_row and ver_row['updated_at'] is not None else datetime.now().isoformat()
            conn.close()

            client_id = body.get('clientId') or ''
            publish_user_event(user['id'], 'state_updated', {"updated_at": updated_at_str, "clientId": client_id})

            self.send_json(200, {"success": True, "updated_at": updated_at_str})
            return

        # ── 6. LOGOUT ──
        if path == '/api/logout':
            token = self.headers.get('X-Session-Token')
            if token:
                conn = get_db()
                cur = conn.cursor()
                cur.execute("DELETE FROM sessions WHERE token = ?", (token,))
                conn.commit()
                conn.close()
            self.send_json(200, {"success": True, "message": "Session invalidated"})
            return

        self.send_json(404, {"error": f"Unknown endpoint: {path}"})


def run_server():
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True
    server_address = (HOST, PORT)
    try:
        httpd = ThreadingHTTPServer(server_address, FlowTrackRequestHandler)
    except OSError:
        fallback_port = PORT + 1
        server_address = (HOST, fallback_port)
        httpd = ThreadingHTTPServer(server_address, FlowTrackRequestHandler)

    actual_port = server_address[1]
    url = f"http://localhost:{actual_port}"
    print("=" * 60)
    print(f"🌿 FlowTrack Database Server Running!")
    print(f"🗄 Database Engine : {db.DB_BACKEND} ({db.DB_FILE_LABEL})")
    print(f"🌐 Host/Port       : {HOST}:{actual_port}")
    print(f"🌐 Web Application : {url}")
    print(f"🔒 REST API Active : {url}/api/db/status")
    print("=" * 60)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping FlowTrack database server...")
        httpd.server_close()


if __name__ == '__main__':
    run_server()
