"""Shared pytest setup."""

import pytest


@pytest.fixture(autouse=True)
def _no_rate_limits_by_default():
    """
    The API test suite makes hundreds of requests from one client, which the
    demo's per-IP rate limits (demo_limits.py) would rightly refuse. Tests of
    the limits themselves turn the limiter back on.
    """
    try:
        import api
    except Exception:  # modules that never import the API are unaffected
        yield
        return
    api.RATE_LIMITER.enabled = False
    api.RATE_LIMITER.reset()
    yield
    api.RATE_LIMITER.enabled = True
    api.RATE_LIMITER.reset()
