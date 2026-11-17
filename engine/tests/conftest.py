import os, shutil, sys
import pytest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
FIX = os.path.join(HERE, "fixtures")


@pytest.fixture
def sample_job(tmp_path):
    """A writable copy of the fictional sample job; returns path to its job.json."""
    dst = tmp_path / "sample_job"
    shutil.copytree(os.path.join(FIX, "sample_job"), dst)
    return str(dst / "job.json")


@pytest.fixture
def settings():
    """Settings with overrides OFF (the default), whatever this PC's local.settings.json says."""
    import dataclasses
    from pro_scripts.config import load_settings
    return dataclasses.replace(load_settings(), allow_gate_overrides=False)
