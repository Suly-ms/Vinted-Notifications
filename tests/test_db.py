"""Integration tests: need TEST_DATABASE_URL pointing at a disposable PostgreSQL database."""

import queue

import core


def test_migrations_are_idempotent(clean_db):
    clean_db.run_migrations()
    params = clean_db.get_all_parameters()
    assert params["ntfy_topic"].startswith("vinted-")
    assert len(params["ntfy_topic"]) == len("vinted-") + 20


def test_queries_crud(clean_db):
    db = clean_db
    message, added = core.process_query(
        "https://www.vinted.fr/catalog?search_text=nike", "Nike"
    )
    assert added
    assert core.process_query("https://www.vinted.fr/catalog?search_text=nike") == (
        "Query already exists.",
        False,
    )
    query_id, url, last_item, name = db.get_queries()[0]
    assert name == "Nike" and last_item is None

    core.process_query("https://www.vinted.fr/catalog?search_text=adidas")
    other_id = db.get_queries()[1][0]
    message, success = core.process_update_query(other_id, url, None)
    assert not success and "already uses" in message

    assert core.process_remove_query(query_id) == ("Query removed.", True)
    assert core.process_remove_query(query_id) == ("Query not found.", False)
    assert core.process_remove_query("1 OR 1=1") == ("Invalid query id.", False)


def test_items_dedupe_and_cascade(clean_db):
    db = clean_db
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    assert db.add_item_to_db(1, "A", query_id, "10.00", 100, None)
    assert not db.add_item_to_db(1, "A", query_id, "10.00", 100, None)
    db.update_last_timestamp(query_id, 50)  # never goes backwards
    assert db.get_last_timestamp(query_id) == 100
    assert db.get_total_items_count() == 1
    db.remove_query_from_db(query_id)
    assert db.get_total_items_count() == 0


def test_parameters_and_allowlist(clean_db):
    db = clean_db
    db.set_parameters({"banwords": "a|||b", "new_key": 5})
    assert db.get_parameter("banwords") == "a|||b"
    assert db.get_parameter("new_key") == "5"
    assert core.process_add_country("fr") == ('Country "FR" added.', True)
    assert core.process_add_country("FR")[1] is False
    assert core.process_add_country("F1")[1] is False
    assert db.get_allowlist() == ["FR"]
    db.clear_allowlist()
    assert db.get_allowlist() == []


def test_clear_item_queue_pipeline(clean_db, fake_item, monkeypatch):
    db = clean_db
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    db.set_parameters({"banwords": "fake", "message_template": "{price} {brand}"})

    items = [
        fake_item(id=3, title="Good", timestamp=300),
        fake_item(id=2, title="FAKE shoes", timestamp=200),
        fake_item(id=1, title="Old", timestamp=100),
    ]
    items_queue, out = queue.Queue(), queue.Queue()
    items_queue.put((items, query_id))
    core.clear_item_queue(items_queue, out)

    sent = [out.get_nowait() for _ in range(out.qsize())]
    assert [n["title"] for n in sent] == ["Old", "Good"]
    assert sent[0]["message"] == "25.0 EUR Nike"
    assert db.get_last_timestamp(query_id) == 300

    # Same batch again: nothing new.
    items_queue.put((items, query_id))
    core.clear_item_queue(items_queue, out)
    assert out.empty()


def test_clear_item_queue_allowlist(clean_db, fake_item, monkeypatch):
    db = clean_db
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    db.add_to_allowlist("FR")
    countries = {1: "FR", 2: "DE", 3: "XX"}
    monkeypatch.setattr(core, "get_user_country", lambda uid: countries[uid])

    items = [
        fake_item(id=i, user_id=i, timestamp=100 + i, title=str(i)) for i in (3, 2, 1)
    ]
    items_queue, out = queue.Queue(), queue.Queue()
    items_queue.put((items, query_id))
    core.clear_item_queue(items_queue, out)
    assert sorted(out.get_nowait()["title"] for _ in range(out.qsize())) == ["1", "3"]
