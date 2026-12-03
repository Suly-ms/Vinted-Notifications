"""Integration tests: need TEST_DATABASE_URL pointing at a disposable PostgreSQL database."""

import queue

import core


def test_migrations_are_idempotent(clean_db):
    clean_db.run_migrations()
    params = clean_db.get_all_parameters()
    assert "ntfy_topic" not in params  # personal settings moved to user_settings
    admin = clean_db.first_admin_id()
    topic = clean_db.get_user_settings(admin)["ntfy_topic"]
    assert topic.startswith("vinted-") and len(topic) == len("vinted-") + 20
    # Migration 011: the repository was renamed.
    assert params["github_url"] == "https://github.com/Suly-ms/deal-watcher"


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
    assert not success and "already has" in message

    admin = db.first_admin_id()
    assert core.process_remove_query(query_id, admin) == ("Query removed.", True)
    assert core.process_remove_query(query_id, admin) == ("Query not found.", False)
    assert core.process_remove_query("1 OR 1=1", admin) == ("Invalid query id.", False)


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
    db.set_parameters({"new_key": 5})
    assert db.get_parameter("new_key") == "5"
    admin = db.first_admin_id()
    assert core.process_add_country("fr", admin) == ('Country "FR" added.', True)
    assert core.process_add_country("FR", admin)[1] is False
    assert core.process_add_country("F1", admin)[1] is False
    assert db.get_allowlist(admin) == ["FR"]
    db.clear_allowlist(admin)
    assert db.get_allowlist(admin) == []


def _seeded_query(db, seen=()):
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    db.mark_seen(query_id, seen)
    db.mark_query_seeded(query_id)
    return query_id


def _run(items, query_id):
    items_queue, out = queue.Queue(), queue.Queue()
    items_queue.put((items, query_id))
    core.clear_item_queue(items_queue, out)
    return [out.get_nowait() for _ in range(out.qsize())]


def test_first_scrape_seeds_without_notifying(clean_db, fake_item):
    db = clean_db
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    db.set_user_settings(db.first_admin_id(), {"banwords": "fake"})
    items = [fake_item(id=9), fake_item(id=7, title="fake"), fake_item(id=5)]
    assert _run(items, query_id) == []  # nothing notified
    assert db.is_query_seeded(query_id)
    assert db.filter_unseen(query_id, [5, 7, 9, 10]) == {"10"}
    # matching listings already online are stored, flagged as not notified
    rows = db.get_items(limit=10)
    assert sorted(r[0] for r in rows) == ["5", "9"]
    assert all(r[9] is False for r in rows)

    # a later new listing is stored and notified
    assert len(_run([fake_item(id=10)] + items, query_id)) == 1
    assert {r[0]: r[9] for r in db.get_items(limit=10)}["10"] is True


def test_clear_item_queue_pipeline(clean_db, fake_item):
    db = clean_db
    query_id = _seeded_query(db, seen=[100, 50])
    db.set_user_settings(
        db.first_admin_id(), {"banwords": "fake", "message_template": "{price} {brand}"}
    )

    items = [  # API order: newest first, NOT id order
        fake_item(id=103, title="Good"),
        fake_item(id=102, title="FAKE shoes"),
        fake_item(id=100, title="Already seen"),
        fake_item(id=60, title="Published late with a low id"),
        fake_item(id=50, title="Old"),
    ]
    sent = _run(items, query_id)
    assert [n["title"] for n in sent] == ["Published late with a low id", "Good"]
    assert sent[1]["message"] == "25.0 EUR Nike"
    assert db.get_total_items_count() == 2

    # Same batch again: nothing new, banned item not retried.
    assert _run(items, query_id) == []


def test_item_found_by_another_query_is_not_renotified(clean_db, fake_item):
    db = clean_db
    query_id = _seeded_query(db)
    db.add_query_to_db("https://www.vinted.fr/catalog?search_text=x&order=newest_first")
    other_id = db.get_queries()[1][0]
    db.mark_query_seeded(other_id)
    assert len(_run([fake_item(id=11)], query_id)) == 1
    assert _run([fake_item(id=11)], other_id) == []


def test_clear_item_queue_allowlist(clean_db, fake_item, monkeypatch):
    db = clean_db
    query_id = _seeded_query(db)
    db.add_to_allowlist("FR", db.first_admin_id())
    countries = {1: "FR", 2: "DE", 3: "XX"}
    monkeypatch.setattr(core, "get_user_country", lambda uid: countries[uid])

    items = [fake_item(id=i, user_id=i, title=str(i)) for i in (3, 2, 1)]
    assert sorted(n["title"] for n in _run(items, query_id)) == ["1", "3"]


def test_changing_query_url_resets_seen_items(clean_db):
    db = clean_db
    query_id = _seeded_query(db, seen=[1, 2])
    url = db.get_query(query_id)[1]
    core.process_update_query(query_id, url, "renamed only")
    assert db.is_query_seeded(query_id)
    assert db.filter_unseen(query_id, [1, 2]) == set()

    core.process_update_query(
        query_id, "https://www.vinted.fr/catalog?search_text=new", None
    )
    assert not db.is_query_seeded(query_id)
    assert db.filter_unseen(query_id, [1, 2]) == {"1", "2"}


def test_prune_seen_items(clean_db):
    db = clean_db
    _seeded_query(db, seen=[1])
    assert db.prune_seen_items(days=30) == 0
    db._execute("UPDATE seen_items SET seen_at = now() - interval '31 days'")
    assert db.prune_seen_items(days=30) == 1


def test_brand_labels_roundtrip(clean_db):
    db = clean_db
    assert core.process_query(
        "https://www.vinted.fr/catalog?brand_ids[]=53", None, {53: "Nike"}
    )[1]
    query_id = db.get_queries()[0][0]
    assert db.get_brand_labels() == {query_id: {"53": "Nike"}}
    core.process_update_query(
        query_id,
        "https://www.vinted.fr/catalog?brand_ids[]=2703",
        None,
        {2703: "Jordan"},
    )
    assert db.get_brand_labels() == {query_id: {"2703": "Jordan"}}


def test_max_price_applies_to_total(clean_db, fake_item):
    db = clean_db
    core.process_query("https://www.vinted.fr/catalog?search_text=x&price_to=20", None)
    query_id = db.get_queries()[0][0]
    db.mark_query_seeded(query_id)
    items = [
        fake_item(
            id=1, title="fits", price="18.00", service_fee="1.60", total_price="19.60"
        ),
        fake_item(
            id=2,
            title="over with fees",
            price="19.50",
            service_fee="1.68",
            total_price="21.18",
        ),
        fake_item(id=3, title="no fee info", price="19.00"),
    ]
    assert sorted(n["title"] for n in _run(items, query_id)) == ["fits", "no fee info"]
    stored = {row[1]: row[8] for row in db.get_items(limit=5)}
    assert str(stored["fits"]) == "19.60" and stored["no fee info"] is None


def test_per_query_seller_countries(clean_db, fake_item, monkeypatch):
    db = clean_db
    core.process_query(
        "https://www.vinted.fr/catalog?search_text=x", None, None, ["FR", "BE"]
    )
    query_id = db.get_queries()[0][0]
    assert db.get_seller_countries(query_id) == ["FR", "BE"]
    db.mark_query_seeded(query_id)
    countries = {1: "FR", 2: "DE", 3: "BE", 4: "XX"}
    monkeypatch.setattr(core, "get_user_country", lambda uid: countries[uid])
    items = [fake_item(id=i, user_id=i, title=str(i)) for i in (4, 3, 2, 1)]
    assert sorted(n["title"] for n in _run(items, query_id)) == ["1", "3", "4"]

    url = db.get_query(query_id)[1]
    core.process_update_query(query_id, url, None, None, [])
    assert db.get_seller_countries() == {query_id: []}


def test_required_words_filter(clean_db, fake_item):
    db = clean_db
    core.process_query(
        "https://www.vinted.fr/catalog?search_text=ryzen", None, None, None, ["3600"]
    )
    query_id = db.get_queries()[0][0]
    assert db.get_required_words(query_id) == ["3600"]
    db.mark_query_seeded(query_id)
    items = [
        fake_item(id=1, title="AMD Ryzen 5 3600"),
        fake_item(id=2, title="Ventirad AMD Wraith"),
        fake_item(id=3, title="Ryzen 5 3600X"),
    ]
    assert sorted(n["title"] for n in _run(items, query_id)) == [
        "AMD Ryzen 5 3600",
        "Ryzen 5 3600X",
    ]
    url = db.get_query(query_id)[1]
    core.process_update_query(query_id, url, None, None, None, ["3600", "processeur"])
    assert db.get_required_words() == {query_id: ["3600", "processeur"]}


def test_excluded_words_filter(clean_db, fake_item):
    db = clean_db
    core.process_query(
        "https://www.vinted.fr/catalog?search_text=ryzen",
        None,
        None,
        None,
        ["3600"],
        ["ventirad", "fan"],
    )
    query_id = db.get_queries()[0][0]
    assert db.get_excluded_words(query_id) == ["ventirad", "fan"]
    db.mark_query_seeded(query_id)
    items = [
        fake_item(id=1, title="AMD Ryzen 5 3600"),
        fake_item(id=2, title="AMD Ryzen 5 3600 cooling FAN"),
        fake_item(id=3, title="Ventirad Ryzen 5 3600"),
    ]
    assert [n["title"] for n in _run(items, query_id)] == ["AMD Ryzen 5 3600"]
    url = db.get_query(query_id)[1]
    core.process_update_query(query_id, url, None, None, None, None, ["box"])
    assert db.get_excluded_words() == {query_id: ["box"]}


def test_get_items_sorting(clean_db):
    db = clean_db
    db.add_query_to_db("https://www.vinted.fr/catalog?order=newest_first")
    query_id = db.get_queries()[0][0]
    db.add_item_to_db(1, "cheap old", query_id, "10.00", 100, None, total_price="11.20")
    db.add_item_to_db(2, "dear new", query_id, "50.00", 300, None, total_price="53.20")
    db.add_item_to_db(3, "mid, no fee info", query_id, "30.00", 200, None)

    def titles(sort):
        return [row[1] for row in db.get_items(limit=10, sort=sort)]

    assert titles("newest") == ["dear new", "mid, no fee info", "cheap old"]
    assert titles("oldest") == ["cheap old", "mid, no fee info", "dear new"]
    assert titles("price_asc") == ["cheap old", "mid, no fee info", "dear new"]
    assert titles("price_desc") == ["dear new", "mid, no fee info", "cheap old"]
    assert titles("1; DROP TABLE items") == titles("newest")
    first = db.get_items(limit=10, query_id=query_id, sort="price_asc")[0]
    assert first[1] == "cheap old"


def test_changing_search_filters_clears_its_items(clean_db, fake_item):
    db = clean_db
    core.process_query(
        "https://www.vinted.fr/catalog?search_text=ryzen+5+3600",
        None,
        None,
        None,
        ["3600"],
    )
    query_id = db.get_queries()[0][0]
    _run([fake_item(id=1, title="Ryzen 5 3600")], query_id)  # seeding stores it
    assert db.get_total_items_count() == 1
    url = db.get_query(query_id)[1]

    # rename only: items kept
    core.process_update_query(query_id, url, "renamed", None, [], ["3600"], [])
    assert db.get_total_items_count() == 1 and db.is_query_seeded(query_id)

    # required words changed (same URL): items cleared, search re-seeded
    core.process_update_query(query_id, url, "renamed", None, [], ["5600"], [])
    assert db.get_total_items_count() == 0 and not db.is_query_seeded(query_id)
    assert db.filter_unseen(query_id, [1]) == {"1"}

    # URL changed: same
    _run([fake_item(id=2, title="Ryzen 5 5600")], query_id)
    assert db.get_total_items_count() == 1
    core.process_update_query(
        query_id,
        "https://www.vinted.fr/catalog?search_text=ryzen+5+5600",
        None,
        None,
        [],
        ["5600"],
        [],
    )
    assert db.get_total_items_count() == 0
    assert core.process_update_query(999, url, None) == ("Query not found.", False)


def test_sources_are_seeded_and_deduplicated_separately(clean_db, fake_item):
    db = clean_db
    query_id = _seeded_query(db, seen=[1])  # seeded on Vinted only
    assert db.is_query_seeded(query_id, "vinted")
    assert not db.is_query_seeded(query_id, "ebay")

    # first eBay batch seeds eBay: stored, nothing notified
    ebay_listing = fake_item(id=1, title="Same id, other source")
    ebay_listing.source = "ebay"
    items_queue, out = queue.Queue(), queue.Queue()
    items_queue.put(([ebay_listing], query_id, "ebay"))
    core.clear_item_queue(items_queue, out)
    assert out.empty() and db.is_query_seeded(query_id, "ebay")
    rows = db.get_items(limit=10)
    assert [(r[0], r[10]) for r in rows] == [("1", "ebay")]
    assert rows[0][11] == "https://www.vinted.fr/items/1"  # url stored

    # the same id on Vinted is a different listing
    assert db.add_item_to_db(1, "Vinted one", query_id, "5", 1, None, source="vinted")
    assert db.get_total_items_count() == 2


def test_changing_sources_resets_the_search(clean_db):
    db = clean_db
    core.process_query(
        "https://www.vinted.fr/catalog?search_text=x",
        search_sources=["vinted"],
        source_options={"ebay": {"marketplace": "EBAY_FR"}},
    )
    query_id = db.get_queries()[0][0]
    db.mark_query_seeded(query_id, "vinted")
    url = db.get_query(query_id)[1]
    core.process_update_query(
        query_id,
        url,
        None,
        search_sources=["vinted", "ebay"],
        source_options={"ebay": {"marketplace": "EBAY_FR"}},
    )
    assert db.get_query_sources(query_id) == (
        ["vinted", "ebay"],
        {"ebay": {"marketplace": "EBAY_FR"}},
    )
    assert not db.is_query_seeded(query_id, "vinted")


def _two_accounts(db):
    alice = db.create_user("alice", "hash-a")
    bob = db.create_user("bob", "hash-b")
    url = "https://www.vinted.fr/catalog?search_text=ryzen&order=newest_first"
    db.add_query_to_db(url, "A", user_id=alice)
    db.add_query_to_db(url, "B", user_id=bob)  # same search, other account: allowed
    qa = db.get_queries(user_id=alice)[0][0]
    qb = db.get_queries(user_id=bob)[0][0]
    for query_id in (qa, qb):
        db.mark_query_seeded(query_id)
    return alice, bob, qa, qb


def test_accounts_get_their_own_notifications(clean_db, fake_item):
    db = clean_db
    alice, bob, qa, qb = _two_accounts(db)
    db.set_user_settings(bob, {"banwords": "ryzen"})
    item = fake_item(id=42, title="Ryzen 5 5600")

    sent_a = _run([item], qa)
    sent_b = _run([item], qb)
    assert [n["user_id"] for n in sent_a] == [alice]
    assert sent_b == []  # bob's own banwords
    assert db.get_total_items_count(user_id=alice) == 1
    assert db.get_total_items_count(user_id=bob) == 0

    db.set_user_settings(bob, {"banwords": ""})
    assert len(_run([fake_item(id=43)], qb)) == 1
    # the same listing is stored once per account
    assert len(_run([fake_item(id=43)], qa)) == 1
    assert db.get_total_items_count() == 3


def test_accounts_cannot_touch_each_others_data(clean_db):
    db = clean_db
    alice, bob, qa, qb = _two_accounts(db)
    assert [q[0] for q in db.get_queries(user_id=alice)] == [qa]
    assert db.get_query(qb, user_id=alice) is None
    assert core.process_remove_query(qb, alice) == ("Query not found.", False)
    url = db.get_query(qa)[1]
    _, success = core.process_update_query(qb, url, "hijack", user_id=alice)
    assert not success and db.get_query(qb)[3] == "B"
    core.process_remove_query("all", alice)
    assert db.get_queries(user_id=bob) and not db.get_queries(user_id=alice)

    core.process_add_country("FR", alice)
    assert db.get_allowlist(bob) == []
    assert set(db.get_brand_labels(user_id=bob)) == {qb}


def test_user_management(clean_db):
    db = clean_db
    assert db.create_user("Carol", "h") is not None
    assert db.create_user("carol", "h") is None  # usernames are case-insensitive
    carol = db.get_user_by_username("CAROL")
    assert carol[1] == "Carol" and carol[3] is False
    settings = db.get_user_settings(carol[0])
    assert settings["ntfy_topic"].startswith("deals-")
    assert settings["notifications_enabled"] == "True"
    import pytest

    with pytest.raises(ValueError):
        db.set_user_settings(carol[0], {"items_per_query": "5"})  # system setting

    db.add_query_to_db("https://www.vinted.fr/catalog?search_text=x", user_id=carol[0])
    assert db.delete_user(carol[0])
    assert db.get_total_queries_count(user_id=carol[0]) == 0


def test_bootstrap_admin(clean_db):
    db = clean_db
    admin = db.first_admin_id()
    assert db.get_user(admin)[2] is None  # created by the migration, no password yet
    assert db.bootstrap_admin("boss", "hash1") == "configured"
    assert db.get_user(admin)[1:3] == ("boss", "hash1")
    assert db.bootstrap_admin("boss", "hash2") is None  # never overwritten
    assert db.get_user(admin)[2] == "hash1"
