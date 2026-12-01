"""Authorized shared terminals: password-only employee login and revocable idle sessions."""
import hashlib
import secrets
import time
from datetime import datetime, timedelta
from threading import BoundedSemaphore
from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, JSONResponse
from .db import SessionLocal
from .models import User, Workstation
from .security import verify_password

COOKIE = 'cotacao_posto'
IDLE_SECONDS = 120  # administrador
EMPLOYEE_SECONDS = 60
SCAN_SLOTS = BoundedSemaphore(2)

def utcnow():
    return datetime.utcnow()

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def device(request, db, lock=False):
    raw = request.cookies.get(COOKIE, '')
    if not raw or len(raw) > 128:
        return None
    stmt = select(Workstation).where(Workstation.device_hash == digest(raw), Workstation.active.is_(True))
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)

def begin_session(request, db, user, terminal):
    request.session.clear()
    request.session.update(user_id=user.id, role=user.role)
    if terminal and user.role in ('employee', 'admin'):
        token = secrets.token_urlsafe(32)
        terminal.session_hash = digest(token)
        terminal.session_user_id = user.id
        terminal.last_activity = utcnow()
        terminal.last_write_off_at = None
        request.session.update(posto_token=token, posto_marker=secrets.token_hex(12))
    db.commit()

def end_session(request, db):
    terminal = device(request, db, lock=True)
    token = request.session.get('posto_token')
    if terminal and token and terminal.session_hash == digest(token):
        terminal.session_hash = None
        terminal.session_user_id = None
        terminal.last_activity = None
        terminal.last_write_off_at = None
        db.commit()
    request.session.clear()

def password_in_use(db, password, exclude_id=None):
    # Check all employees, including inactive ones, so reactivation is safe.
    return any(verify_password(password, u.password_hash) for u in db.scalars(select(User).where(User.role == 'employee')) if u.id != exclude_id)

def deadline(terminal, role):
    fixed = role == 'employee' and terminal.last_write_off_at is not None
    anchor = terminal.last_write_off_at if fixed else terminal.last_activity
    limit = EMPLOYEE_SECONDS if role == 'employee' else IDLE_SECONDS
    return (anchor + timedelta(seconds=limit) if anchor else None), fixed


def matching_session(request, terminal, now):
    token = request.session.get('posto_token')
    role = request.session.get('role')
    if not token or not terminal or terminal.session_hash != digest(token) or terminal.session_user_id != request.session.get('user_id'):
        return False
    expires, _ = deadline(terminal, role)
    return expires is not None and expires > now


def session_valid(request, refresh=False):
    if not request.session.get('posto_token'):
        return False
    with SessionLocal() as db:
        terminal = device(request, db, lock=refresh)
        now = utcnow()
        if not matching_session(request, terminal, now):
            return False
        user = db.get(User, terminal.session_user_id)
        if not user or not user.active or user.role not in ('employee', 'admin') or user.role != request.session.get('role'):
            return False
        expires, fixed = deadline(terminal, user.role)
        if refresh and not fixed:
            terminal.last_activity = now
            expires, fixed = deadline(terminal, user.role)
            db.commit()
        request.state.posto_remaining_ms = max(0, int((expires - utcnow()).total_seconds() * 1000))
        request.state.posto_fixed = fixed
        return True


def record_write_off(request, db, user):
    # Same DB transaction as the product write-off; never renew a failed save.
    terminal = device(request, db, lock=True)
    now = utcnow()
    if not matching_session(request, terminal, now) or user.role != 'employee' or terminal.session_user_id != user.id:
        return False
    terminal.last_write_off_at = now
    terminal.last_activity = now
    return True


async def workstation_guard(request, call_next):
    path = request.url.path
    if path.startswith('/static/') or path == '/healthz':
        return await call_next(request)
    if request.session.get('posto_token') and not await run_in_threadpool(session_valid, request):
        request.session.clear()
        # Allow the login screen and lock endpoint to finish normally.
        if path not in ('/posto', '/login', '/posto/bloquear', '/logout'):
            if 'text/html' in request.headers.get('accept', ''):
                response = RedirectResponse('/posto?expirado=1', 303)
            else:
                response = JSONResponse({'detail': 'Sessão do posto expirada.'}, status_code=401)
            response.headers['Cache-Control'] = 'no-store'
            return response
    response = await call_next(request)
    if request.cookies.get(COOKIE) or path.startswith('/posto') or path == '/login':
        response.headers['Cache-Control'] = 'no-store, private, max-age=0'
    return response
