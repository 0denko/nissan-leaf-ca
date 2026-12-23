"""Unit tests for pure helpers (no Home Assistant needed)."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(
    0, str(Path(__file__).parent.parent / "custom_components" / "nissan_leaf_ca")
)

from util import any_door_open, to_km  # noqa: E402


def test_to_km():
    assert to_km(174, "km") == 174.0
    assert to_km(100, "mi") == 160.9
    assert to_km(50, None) == 50.0
    assert to_km(None, "km") is None


def _doors(**kw):
    base = dict(
        front_left=SimpleNamespace(is_open=False),
        front_right=SimpleNamespace(is_open=False),
        rear_left=SimpleNamespace(is_open=False),
        rear_right=SimpleNamespace(is_open=False),
        is_trunk_open=False,
        is_hood_open=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_any_door_open():
    assert any_door_open(_doors()) is False
    assert any_door_open(_doors(is_trunk_open=True)) is True
    assert any_door_open(None) is None
    unknown = _doors(
        front_left=None, front_right=None, rear_left=None, rear_right=None,
        is_trunk_open=None, is_hood_open=None,
    )
    assert any_door_open(unknown) is None
