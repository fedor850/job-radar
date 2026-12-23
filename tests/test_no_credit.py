"""An empty API balance must not build a backlog that eats the next top-up."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jobradar.pipeline import AIOutOfCredit, AIUnavailable, Pipeline  # noqa: E402


class FakeDB:
    def __init__(self):
        self.updates = []

    def update_job(self, job_id, **fields):
        self.updates.append(fields)


def run(exc, skip):
    p = Pipeline.__new__(Pipeline)
    p.db = FakeDB()
    p.settings = {"ai.skip_backlog_without_credit": skip}

    async def boom(*a):
        raise exc

    p._evaluate = boom
    result = asyncio.run(p.evaluate(1, None, "x"))
    return result, p.db.updates[-1]


@pytest.mark.parametrize("exc,skip,stage", [
    (AIOutOfCredit("credit balance is too low"), True, "skipped_no_credit"),
    (AIOutOfCredit("credit balance is too low"), False, "error"),
    (AIUnavailable("overloaded"), True, "error"),
])
def test_backlog(exc, skip, stage):
    _, upd = run(exc, skip)
    assert upd["stage"] == stage
