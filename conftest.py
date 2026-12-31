"""Public suite. CI explicitly selects the Windows file-link check."""
from pathlib import Path
import pytest


def pytest_collection_modifyitems(items):
    for item in items:
        if item.nodeid == "tests/test_local_files_secrets_send_b11.py::test_demo_file_exclusive_and_symlink_not_followed":
            item.add_marker(pytest.mark.requires_windows_symlink)
        if item.nodeid == "tests/test_local_files_secrets_send_b11.py::test_endpoint_change_requires_reconfirmation":
            item.add_marker(pytest.mark.legacy_contract)
