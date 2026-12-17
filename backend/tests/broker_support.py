"""Readiness checks for the Redis-backed Celery worker processes used by tests."""

import time

import pytest


def wait_for_worker(app, process, node):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"Celery worker exited before becoming ready (exit {process.returncode})")
        replies = app.control.ping(destination=[node], timeout=1)
        if any(reply.get(node, {}).get("ok") == "pong" for reply in replies):
            return
        time.sleep(0.2)
    pytest.fail(f"Celery worker {node} did not respond to its broker readiness probe")
