import os
import sys
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db"))
os.environ.setdefault("ADMIN_TOKEN", "adm")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
