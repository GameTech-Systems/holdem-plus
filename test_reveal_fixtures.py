"""
The client's reveal tests (tools/client_tests/) play back states recorded from the API. If the shape or content of
/state, /hands or the dealing order changes, the recording changes: fail here until the fixtures are regenerated.
"""

import subprocess
import sys
from pathlib import Path

RECORDER = Path(__file__).parent / "tools" / "client_tests" / "record_fixtures.py"


def test_the_recorded_fixtures_match_the_api():
    # Its own process: the recorder pins ids and the deck by patching modules.
    result = subprocess.run([sys.executable, str(RECORDER), "--check"], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
