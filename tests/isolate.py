"""Tests never see the settings, keys, cloud account or MCP servers of whoever runs them. Imported first by every test module."""
import atexit
import os
import shutil
import tempfile

from voicepilot.core import config
from voicepilot.integrations import mcp_remote

_folder = tempfile.mkdtemp(prefix="rory-test-")
atexit.register(shutil.rmtree, _folder, ignore_errors=True)
config.CONFIG_DIR = _folder
config.CONFIG_FILE = os.path.join(_folder, "config.json")
config._cache = None
config.DEFAULTS["ollama_url"] = "http://127.0.0.1:9"  # no model answers a unit test, here or on GitHub
mcp_remote.CONFIG_DIR = _folder
mcp_remote.SERVERS_FILE = os.path.join(_folder, "mcp_servers.json")
for _name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "RORY_CLOUD_KEY"):
    os.environ.pop(_name, None)
