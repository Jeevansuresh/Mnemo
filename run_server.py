"""Starts Mnemo's server from any folder. Optional:  --db <memory file>"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
if "--db" in sys.argv[1:-1]:
    os.environ["MNEMO_DB"] = sys.argv[sys.argv.index("--db") + 1]
from mnemo.server import main  # noqa: E402

main()
