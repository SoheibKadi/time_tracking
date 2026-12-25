"""Agent test conftest: mock heavy platform dependencies before any agent imports."""
import os
import sys
import tempfile
from unittest.mock import MagicMock

# Never touch the developer's real agent.db, agent.env or spool folder. Values set
# here win over agent.env because load_dotenv() does not override the environment.
_tmp = tempfile.mkdtemp(prefix="agent-tests-")
os.environ.update({
    "AGENT_DB_PATH": os.path.join(_tmp, "agent.db"),
    "SPOOL_DIR": os.path.join(_tmp, "spool"),
    "SERVER_URL": "http://agent-tests.invalid",
    "ACCESS_TOKEN": "",
    "REFRESH_TOKEN": "",
    "CONTRACT_ID": "",
    "ACTIVITY_SCALE_FACTOR": "150",
})

# Prevent import errors for packages not installed in the test environment
for _mod in [
    "PyQt6", "PyQt6.QtWidgets", "PyQt6.QtGui", "PyQt6.QtCore",
    "mss", "mss.tools",
    "pynput", "pynput.keyboard", "pynput.mouse",
]:
    sys.modules.setdefault(_mod, MagicMock())
