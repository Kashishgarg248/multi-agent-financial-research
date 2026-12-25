"""Run this first:  python check_env.py   - confirms every library loads on this computer."""
import importlib
import sqlite3
import sys

print("Python", sys.version.split()[0], "| SQLite", sqlite3.sqlite_version)
bad = 0
for m in ["flask", "werkzeug", "jinja2", "markupsafe", "pypdf", "pytest"]:
    try:
        importlib.import_module(m)
        print("OK     ", m)
    except Exception as e:
        bad += 1
        print("BLOCKED", m, "-", str(e)[:100])
try:
    importlib.import_module("reportlab")
    print("OK      reportlab (PDF reports)")
except Exception:
    print("MISSING reportlab: everything works except PDF export. To enable it:  pip install reportlab")
for opt, why in (("numpy", "faster vector search (a pure-Python fallback exists)"), ("chromadb", "optional ChromaDB vector backend")):
    try:
        importlib.import_module(opt)
        print("OK      ", opt, f"({why})")
    except Exception:
        print("optional", opt, "not installed:", why)
print("\nAll good. Next: python run.py" if not bad else "\nSome libraries failed to load. Send this output to your helper.")
