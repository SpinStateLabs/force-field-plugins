"""Muse accepts a script file in one hook only, and the gate has the bridge. This one starts the bridge at session start."""
import pathlib
import runpy
import sys

bridge = str(pathlib.Path(__file__).resolve().parents[1] / "core" / "bridge" / "ff_bridge.py")
sys.argv = [bridge, "session", "--host", "muse"]
runpy.run_path(bridge, run_name="__main__")
