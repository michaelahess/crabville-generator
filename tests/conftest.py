import os, sys, tempfile
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["CRABVILLE_DATA"] = tempfile.mkdtemp(prefix="crabville-test-")
import crabville  # noqa: E402  (adds crabville/gen to sys.path)


@pytest.fixture(scope="session")
def c1():
    """Full-resolution C1 (S-footprint stacking cap), generated once (about 20 s)."""
    import crabrock as cr
    from crabville import jobs, settings
    settings.ensure_dirs()
    parts, enf, info, meta = jobs.world_parts(dict(id="C1"))
    return parts["main"], info
