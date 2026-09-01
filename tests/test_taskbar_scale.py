"""Device-to-logical conversion for the taskbar widget.

The regression these guard: win32 reports the taskbar in device pixels while
Qt positions windows in device-independent ones. On a 4K monitor at 150% the
two differ by half a screen, which put the widget outside the desktop.
"""

from __future__ import annotations

import pytest

# taskbar_widget needs Qt at import time; CI runs the pure-logic tests
# without PySide6, so skip there (the release workflow still runs these).
pytest.importorskip("PySide6")

from src.ui.taskbar_widget import _Scale, _scale_for
from src.ui.win32_taskbar import Rect


def scaled(factor: float, device_origin=(0, 0), logical_origin=(0, 0)) -> _Scale:
    return _Scale(
        factor=factor, device_origin=device_origin, logical_origin=logical_origin
    )


def unscaled() -> _Scale:
    return _Scale()


class TestLength:
    def test_leaves_lengths_alone_at_100_percent(self):
        assert unscaled().length(46) == 46

    def test_shrinks_a_device_length_to_logical(self):
        assert scaled(1.5).length(46) == 31

    def test_grows_a_logical_length_back_to_device(self):
        assert scaled(1.5).device_length(31) == 46


class TestPoint:
    def test_leaves_positions_alone_at_100_percent(self):
        assert unscaled().point(3444, 2114) == (3444, 2114)

    def test_maps_a_taskbar_position_into_the_desktop(self):
        # 4K bar at y=2114 lands inside a 2560x1440 logical desktop.
        assert scaled(1.5).point(3444, 2114) == (2296, 1409)

    def test_round_trips_through_device_coordinates(self):
        scale = scaled(1.5)
        assert scale.device_point(*scale.point(3444, 2114)) == (3444, 2114)

    def test_measures_from_the_monitor_the_taskbar_is_on(self):
        # A second monitor that starts at -1920 in both systems.
        scale = scaled(1.5, device_origin=(-1920, 0), logical_origin=(-1920, 0))
        assert scale.point(-1920, 0) == (-1920, 0)
        assert scale.point(-1920 + 300, 0) == (-1920 + 200, 0)


class TestRect:
    def test_converts_a_whole_taskbar_rectangle(self):
        rect = scaled(1.5).rect(Rect(0, 2114, 3840, 2160))
        assert (rect.left(), rect.top()) == (0, 1409)
        assert (rect.width(), rect.height()) == (2560, 31)


class TestScaleFor:
    def test_falls_back_to_1_to_1_without_a_taskbar(self):
        assert _scale_for(None) == unscaled()


@pytest.mark.parametrize(
    "factor, device, logical",
    [(1.0, 100, 100), (1.25, 100, 80), (1.5, 150, 100), (2.0, 200, 100)],
    ids=["100%", "125%", "150%", "200%"],
)
def test_converts_at_every_common_scaling_factor(factor, device, logical):
    scale = scaled(factor)
    assert scale.length(device) == logical
    assert scale.device_length(logical) == device
