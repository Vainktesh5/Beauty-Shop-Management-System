import os
from flask import Flask, redirect, url_for
from dotenv import load_dotenv
load_dotenv()
def create_app():
    app=Flask(__name__)
    app.config["SECRET_KEY"]=os.getenv("FLASK_SECRET_KEY","dev-only-change-me")
    app.config["SESSION_COOKIE_HTTPONLY"]=True
    app.config["SESSION_COOKIE_SAMESITE"]="Lax"
    from .routes import bp
    app.register_blueprint(bp)
    @app.get("/")
    def home(): return redirect(url_for("main.dashboard"))
    return app
