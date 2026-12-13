"""Pytest bootstrap for the OpenAmika repo layout.

The suite was written against the original build workspace (one merged `payload/` dir).
In this repo the brain lives in brain/ and the speech layer in speech/ — po_contract.py
is installed identically in both, so the duplicate module name is harmless. Individual
tests still insert the legacy `payload` path themselves; that path simply doesn't exist
here and these entries win instead.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "speech", ROOT / "brain"):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


@pytest.fixture(scope="session")
def launcher_logs(tmp_path_factory):
    """Where the launcher's own trail goes during the suite: a folder of the run's, never the checkout's logs/."""
    return tmp_path_factory.mktemp("launcher-logs")


@pytest.fixture(autouse=True)
def launcher_log_kept_out_of_the_checkout(request, monkeypatch, launcher_logs):
    """launch.log() appends to logs/launcher.log of the folder it runs from. The suite runs in an install's own
    folder too (README_IF_YOU_ARE_AI_AGENT.md section 10), and a test that moves a reserved port or starts her pet
    window would write its lines into her real launcher.log, and so into her diagnose zip. The copy of launch.py a
    test module holds (imported, or loaded under a name of its own, which sys.modules does not list) writes into a
    folder of the run instead; a test that sets LOGS itself does so after this, and its own value holds."""
    held = vars(request.module).values() if request.module is not None else ()
    for module in [*held, sys.modules.get("launch")]:
        if (isinstance(module, type(sys)) and getattr(module, "LOGS", None) == ROOT / "logs"
                and callable(getattr(module, "log", None))):
            monkeypatch.setattr(module, "LOGS", launcher_logs)
