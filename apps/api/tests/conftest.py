"""The agent's tests need a real Postgres with pgvector. They run when
TEST_DATABASE_URL names one, which is emptied first, and are skipped otherwise."""

import os

URL = os.environ.get("TEST_DATABASE_URL")
if URL:
    os.environ["DATABASE_URL"] = URL
os.environ.setdefault("POSTHOG_API_KEY", "")
