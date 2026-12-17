"""Starts the web app from any folder: python okee_ui.py [--port 8765]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from okee.cli import main  # noqa: E402

main(["ui"] + sys.argv[1:])
