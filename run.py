"""Start the whole app (API + React UI) with:  python run.py   then open http://localhost:8000"""
import logging

from app.server import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app()
    print("\n  Financial Research Workspace is running at  http://localhost:8000\n  Press Ctrl+C to stop.\n")
    app.run(host="127.0.0.1", port=8000, threaded=True, use_reloader=False)
