"""Tests for the live histogram adapter's LiveViewer.

The IPC subscriber sockets are replaced with fakes, so no odin-data processes are needed.
"""

from unittest.mock import patch

import pytest

from hexitec.live_histogram_adapter import LiveViewer


class FakeSubSocket(object):
    """Stand-in for SubSocket: an endpoint and a frame count, no IPC."""

    def __init__(self, parent, endpoint):
        self.parent = parent
        self.endpoint = endpoint
        self.frame_count = 0

    def cleanup(self):
        pass


@pytest.fixture
def viewer():
    """LiveViewer subscribed to two fake endpoints."""
    with patch("hexitec.live_histogram_adapter.SubSocket", FakeSubSocket):
        yield LiveViewer(["tcp://127.0.0.1:5020", "tcp://127.0.0.1:5021"], "jet")


def test_get_frame_counts(viewer):
    """Test frame counts are reported per endpoint."""
    viewer.ipc_channels[0].frame_count = 3
    response, content_type, status = viewer.get("frame_counts")
    assert status == 200
    assert response["frame_counts"] == {"tcp://127.0.0.1:5020": 3, "tcp://127.0.0.1:5021": 0}


def test_set_frame_counts(viewer):
    """Test a PUT to frame_counts sets the named endpoints' counts (it used to raise)."""
    viewer.ipc_channels[0].frame_count = 7
    viewer.ipc_channels[1].frame_count = 9

    viewer.set("frame_counts", {"tcp://127.0.0.1:5020": 0})

    assert viewer.ipc_channels[0].frame_count == 0
    assert viewer.ipc_channels[1].frame_count == 9     # Not named in the request, unchanged


def test_set_frame_counts_ignores_unknown_endpoint(viewer):
    """Test a PUT naming an endpoint that isn't subscribed changes nothing."""
    viewer.set("frame_counts", {"tcp://127.0.0.1:9999": 5})
    assert [c.frame_count for c in viewer.ipc_channels] == [0, 0]
