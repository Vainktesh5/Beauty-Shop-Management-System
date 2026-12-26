from app import create_app
from waitress import serve
import os
app = create_app()
if __name__ == "__main__":
    serve(app, host=os.getenv("APP_HOST","0.0.0.0"), port=int(os.getenv("APP_PORT","5000")), threads=16)
