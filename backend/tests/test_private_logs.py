"""Optional task: a search of our logs finds no victim's phone number."""

import logging

import pytest

from app.config import Settings
from app.private_logs import hide, matching, read_log, set_up_logs


@pytest.mark.parametrize(
    "number",
    ["01XXX-110234", "01712345678", "+8801712345678", "8801XXX110234", "+88 017 1234-5678", "01712-345678", "০১৭১২৩৪৫৬৭৮"],
)
def test_a_phone_number_is_hidden_however_it_is_written(number):
    assert hide(f"caller {number}, please") == "caller [phone], please"


@pytest.mark.parametrize(
    "line",
    [
        "2027-01-01 12:52:08,992 INFO app.worker: run R-50: event 101 processed",
        "REQUEST_FREEZE 130,000 Tk BC-8836 under BC-M04, TX-7043816, MSG-909, FZ-1",
        "action #1101: 2027-01-01T23:10:00+06:00",
    ],
)
def test_ordinary_lines_stay_readable(line):
    assert hide(line) == line


@pytest.fixture
def log_file(tmp_path):
    root = logging.getLogger()
    before = list(root.handlers)
    path = str(tmp_path / "logs" / "test.log")
    set_up_logs(path, ["the-secret-key"])
    yield path
    for handler in set(root.handlers) - set(before):
        root.removeHandler(handler)
        handler.close()


def test_a_crash_that_quotes_a_customer_leaves_no_number_and_no_key(log_file):
    log = logging.getLogger("test.crash")
    try:
        raise ValueError({"owner": "Somebody", "phone": "01XXX-110234", "header": "Bearer the-secret-key"})
    except ValueError:
        log.exception("a library failed for %s", "+8801712345678")

    lines = read_log(log_file)
    text = "\n".join(lines)
    assert "Traceback" in text and "ValueError" in text
    assert "110234" not in text and "345678" not in text and "the-secret-key" not in text
    assert matching(lines, "01XXX-110234") == matching(lines, "01712 345678") == []
    assert len(matching(lines, "a library failed")) == 1


def test_the_lines_of_the_web_server_are_covered(log_file):
    handler = logging.StreamHandler()
    access = logging.getLogger("uvicorn.access")
    access.addHandler(handler)
    try:
        set_up_logs(log_file, [])
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "GET /x?q=01XXX-110234", None, None)
        assert handler.format(record) == "GET /x?q=[phone]"
    finally:
        access.removeHandler(handler)


def test_every_secret_of_the_settings_is_known_to_the_logs():
    settings = Settings(
        _env_file=None, city_url="http://c", city_key="city-key", openai_api_key="openai-key", admin_password="admin-pass",
        database_url="postgresql://u:data%40base@host/db",
    )  # fmt: skip
    assert settings.secrets() == ["city-key", "openai-key", "admin-pass", "data@base"]
