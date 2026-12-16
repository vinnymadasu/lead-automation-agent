import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Tests always run offline, whatever is in a developer's .env.
os.environ["LLM_PRIMARY"] = "heuristic"
os.environ["LLM_FALLBACK"] = "heuristic"

from leadflow.actions.delivery import SimulatedChannel  # noqa: E402
from leadflow.config import get_settings  # noqa: E402
from leadflow.crm.store import Repository  # noqa: E402
from leadflow.llm.heuristic import HeuristicModel  # noqa: E402
from leadflow.pipeline import Pipeline  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 16, 10, 0, tzinfo=IST)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_pipeline(tmp_path, clock):
    def _make(*, clients=None, channel=None, repo=None, **overrides):
        settings = get_settings(db_path=":memory:", retry_sleep=False,
                                dead_letter_path=str(tmp_path / "dead_letter.jsonl"), **overrides)
        repo = repo or Repository(":memory:", clock=clock, retry_sleep=False)
        return Pipeline(settings, repo=repo, clients=clients or [HeuristicModel()],
                        channel=channel or SimulatedChannel(), clock=clock)
    return _make


def ig_dm(mid, username, text):
    return {"object": "instagram", "entry": [{"id": "1", "time": 1, "messaging": [{
        "sender": {"id": f"IGSID-{username}", "username": username}, "timestamp": 1797393000000,
        "message": {"mid": mid, "text": text}}]}]}


def web(submission_id, **fields):
    return {"submission_id": submission_id, "fields": fields}


HOT_DM = ("I'm the owner of Spice Route Restaurants in Hyderabad. Need an online ordering app ASAP, "
          "launch in 3 weeks. Budget around 4-5 lakhs.")
WARM_WEB = dict(name="Suresh Raman", email="suresh@example.com", company="Suresh & Associates",
                message="We're a small CA firm in Chennai looking for a new website with a document upload area. "
                        "Not sure about budget yet. Probably in the next 2-3 months.")
