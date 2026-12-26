from functools import wraps
from flask import session, redirect, url_for, request, jsonify
from werkzeug.security import check_password_hash
from .db import db_cursor
def login_required(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        if not session.get("user_id"):
            if request.path.startswith("/api/"):
                return jsonify(error="Session expired. Please login again."), 401
            return redirect(url_for("main.login"))
        return fn(*a,**kw)
    return wrapped
def authenticate(username,password):
    with db_cursor() as cur:
        cur.execute("SELECT * FROM app_users WHERE username=%s AND is_active=true",(username,))
        u=cur.fetchone()
    return u if u and check_password_hash(u["password_hash"],password) else None
