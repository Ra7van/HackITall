"""Test helper: run spicebot as if the server were an older version without zones[].storeIds."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spicebot import state  # noqa: E402

_orig = state.World.apply_game_state


def _stripped(self, gs):
    for z in gs.get("zones") or []:
        z.pop("storeIds", None)
    return _orig(self, gs)


state.World.apply_game_state = _stripped
from spicebot.__main__ import main  # noqa: E402

main()
