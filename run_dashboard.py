"""Starts the dashboard from any folder:  python run_dashboard.py --demo"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from mnemo.dashboard import main  # noqa: E402

main()
