"""When the accessibility bus is gone, Rory does without it. Its library would crash the helper process instead."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import socket
import tempfile
import unittest
from unittest import mock

from voicepilot.integrations import a11y, fields, mcp_bridge, text_focus


class Bus(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "bus_0")
        env = mock.patch.dict(os.environ, {"AT_SPI_BUS_ADDRESS": f"unix:path={self.path},guid=0123"})
        env.start()
        self.addCleanup(env.stop)

    def listen(self):
        s = socket.socket(socket.AF_UNIX)
        s.bind(self.path)
        s.listen()
        return s

    def test_a_bus_that_listens_is_alive(self):
        with self.listen():
            self.assertTrue(a11y.alive())

    def test_a_socket_file_nobody_listens_on_is_not(self):
        self.listen().close()  # the file stays: this is what the crashes on 2026-12-22 looked like
        self.assertTrue(os.path.exists(self.path))
        self.assertFalse(a11y.alive())

    def test_no_bus_at_all(self):
        self.assertFalse(a11y.alive())

    def test_no_helper_is_started_without_a_bus(self):
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(text_focus.focused(), text_focus.UNKNOWN)
            with self.assertRaises(RuntimeError):
                fields.TreeFields()
        run.assert_not_called()
        popen.assert_not_called()

    def test_kwin_mcp_is_not_asked_for_the_tree_without_a_bus(self):
        bridge = mock.Mock(links={"kwin": mock.Mock()})
        for name in mcp_bridge.KWIN_TREE:
            out = mcp_bridge.Bridge.call(bridge, "kwin", name, {}, True)
            self.assertEqual(out["outcome"], "unavailable")
        bridge.links["kwin"].session.call_tool.assert_not_called()


if __name__ == "__main__":
    unittest.main()
