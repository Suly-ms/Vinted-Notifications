from rss_feed_plugin.rss_feed import RSSFeed


def test_feed_keeps_only_max_items_and_escapes_content():
    feed = RSSFeed(queue=None, max_items=2)
    for i in range(3):
        feed.add_item(
            {
                "title": f"Item {i} <script>",
                "message": "price & brand",
                "url": f"https://www.vinted.fr/items/{i}",
                "photo_url": None,
            }
        )
    xml = feed.build_feed().decode()
    assert "items/0" not in xml
    assert "items/1" in xml and "items/2" in xml
    assert "<script>" not in xml
    assert "&lt;script&gt;" in xml
    # newest first
    assert xml.index("items/2") < xml.index("items/1")
