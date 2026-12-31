"""
Face Image Finder — entry point.

Project layout:
  backend.py  detection, scanning and copying (no GUI)
  ui.py       Tkinter window, preview and background-thread glue
  human_finder.py  this launcher

Run:
  pip install -r requirements.txt
  python human_finder.py
"""

from ui import main

if __name__ == "__main__":
    main()
