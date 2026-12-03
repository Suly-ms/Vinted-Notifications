import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# Integration tests use a dedicated database that is wiped before each test. Never point this at real data.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL


@pytest.fixture
def clean_db():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    import psycopg

    import db

    db.close_pool()
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    db.run_migrations()
    yield db
    db.close_pool()


class FakeItem:
    """Minimal stand-in for pyVintedVN.items.item.Item."""

    def __init__(self, id=1, title="Nike Air", timestamp=None, **kwargs):
        self.id = id
        self.title = title
        self.brand_title = kwargs.get("brand_title", "Nike")
        self.size_title = kwargs.get("size_title", "42")
        self.price = kwargs.get("price", "25.0")
        self.currency = kwargs.get("currency", "EUR")
        self.photo = kwargs.get("photo", "https://images.vinted.net/1.jpg")
        self.url = kwargs.get("url", f"https://www.vinted.fr/items/{id}")
        self.raw_timestamp = timestamp
        self.raw_data = {"user": {"id": kwargs.get("user_id", 99)}}
        self.seller_id = kwargs.get("user_id", 99)
        self.service_fee = kwargs.get("service_fee")
        self.total_price = kwargs.get("total_price")
        self.is_promoted = False


@pytest.fixture
def fake_item():
    return FakeItem
