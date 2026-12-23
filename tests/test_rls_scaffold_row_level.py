"""Row-level RLS check against disposable Postgres via Docker.

Skipped when Docker is unavailable.
"""

import shutil
import subprocess

import pytest


def test_rls_row_level_filtering():
    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    repo_root = "scripts/test_rls_scaffold_row_level.sh"
    subprocess.run(["bash", repo_root], check=True, capture_output=True, text=True)
