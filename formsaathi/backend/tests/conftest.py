import os
import sys

import pytest

# Ensure backend folder is in sys.path for test discovery
backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)


@pytest.fixture(autouse=True)
def _reset_rate_limiter_between_tests():
    """Keep single-process rate limiter isolated across independent pytest cases."""
    from app.services.security import rate_limiter

    rate_limiter.reset()
    yield
    rate_limiter.reset()
