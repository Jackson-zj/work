import logging


def test_configure_logging_persists_messages_to_file(tmp_path):
    from app.main import configure_logging

    log_path = tmp_path / "inventory-alert.log"
    handler = configure_logging(log_path)
    try:
        logging.getLogger("inventory_alert").error(
            "persistent diagnostic message"
        )
        handler.flush()
        content = log_path.read_text(encoding="utf-8")
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()

    assert "persistent diagnostic message" in content
