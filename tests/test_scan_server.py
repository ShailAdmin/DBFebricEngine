"""Reports of servers."""

import subprocess
from pathlib import Path

import pytest

from scanfabric import server
from scanfabric.engine import examine
from scanfabric.providers import Problem

SCRIPT = Path(server.__file__).parent / "agent.sh"


def test_this_machine():
    text = subprocess.run(["sh", str(SCRIPT), "sft_x", "--print"], capture_output=True, text=True, timeout=100).stdout
    p = server.read(text)
    assert server.about(p)["kernel"]
    results = examine(p, "server")
    assert len(results) == 20 and not [e for _, _, e in results.values() if e and "stopped with an error" in e]


@pytest.mark.parametrize("text", ["", "=== version\n1\n=== end\n", "=== version\n2\n=== machine\n" + "a" * 32 + "\n=== host\nx\n=== end\n", "\x00" * 50])
def test_bad_reports(text):
    with pytest.raises(Problem):
        server.read(text)
