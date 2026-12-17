from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.db.session import get_session


@pytest.mark.parametrize("fail", [False, True])
def test_request_session_closes_on_success_and_failure(fail: bool) -> None:
    session = MagicMock()
    factory = MagicMock()
    factory.return_value.__enter__.return_value = session
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=factory)))
    dependency = get_session(request)
    assert next(dependency) is session
    if fail:
        with pytest.raises(RuntimeError, match="request failed"):
            dependency.throw(RuntimeError("request failed"))
    else:
        with pytest.raises(StopIteration):
            next(dependency)
    factory.return_value.__exit__.assert_called_once()
