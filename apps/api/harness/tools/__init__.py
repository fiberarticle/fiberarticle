"""Everything the agent can do. Importing a module adds its tools."""

from harness.tools import connected, files, find, journals, own, read, research, work, write  # noqa: F401
from harness.tools.base import REGISTRY

TOOLS = REGISTRY
# Only where the box can be made (sandbox.available).
RUNS_CODE = {"run_command"}
# Only with a connected service.
CONNECTED = {"connector_guide", "use_connector"}
HELPER_TOOLS = {name: t for name, t in REGISTRY.items() if t.helpers}
