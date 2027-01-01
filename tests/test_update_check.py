"""The update check: what a newer release looks like to the web process."""
from __future__ import annotations

import asyncio
import logging

import httpx
import pytest

from bacpack.models import ServerSettings, get_or_create_settings
from bacpack.update_check import UpdateChecker

RELEASES = "https://github.com/dmpatters/BACpack/releases"


def _release(tag: str) -> dict:
    return {"tag_name": tag, "html_url": f"{RELEASES}/tag/{tag}"}


def _checker(session_factory, handler, **kwargs):
    requests: list[httpx.Request] = []

    def recording(request):
        requests.append(request)
        return handler(request)

    checker = UpdateChecker(
        session_factory,
        installed="1.1.0",
        transport=httpx.MockTransport(recording),
        **kwargs,
    )
    checker.requests = requests
    return checker


def _answer(payload):
    return lambda request: httpx.Response(200, json=payload)


def _set_switch(session_factory, value: bool):
    with session_factory() as session:
        get_or_create_settings(session).update_check_enabled = value
        session.commit()


async def test_a_newer_release_is_kept_with_its_link(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    await checker.check_once()
    assert checker.latest_version == "1.2.0"
    assert checker.release_url == f"{RELEASES}/tag/v1.2.0"
    assert checker.checked_at is not None


async def test_the_request_names_the_repo_and_the_installed_version(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    await checker.check_once()
    (request,) = checker.requests
    assert str(request.url) == "https://api.github.com/repos/dmpatters/BACpack/releases/latest"
    assert request.headers["user-agent"] == "BACpack/1.1.0"


@pytest.mark.parametrize("tag", ["v1.1.0", "1.1.0", "v1.0.3", "v1.1.0rc1"])
async def test_the_same_or_an_older_release_is_not_an_update(session_factory, tag):
    checker = _checker(session_factory, _answer(_release(tag)))
    await checker.check_once()
    assert checker.latest_version is None
    assert checker.release_url is None


async def test_an_older_answer_clears_a_newer_one_found_earlier(session_factory):
    answers = [_release("v1.2.0"), _release("v1.1.0")]
    checker = _checker(session_factory, lambda request: httpx.Response(200, json=answers.pop(0)))
    await checker.check_once()
    await checker.check_once()
    assert checker.latest_version is None


async def test_a_tag_that_does_not_parse_is_ignored(session_factory):
    checker = _checker(session_factory, _answer(_release("nightly-build")))
    await checker.check_once()
    assert checker.latest_version is None
    assert checker.checked_at is None


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(403, json={"message": "rate limit"}),
        lambda request: httpx.Response(500),
        lambda request: httpx.Response(200, content=b"not json"),
        lambda request: httpx.Response(200, json=["no", "object"]),
        lambda request: httpx.Response(200, json={"tag_name": "v9.0.0"}),
        lambda request: httpx.Response(200, json={"tag_name": "v9.0.0", "html_url": "https://evil.example/x"}),
        lambda request: (_ for _ in ()).throw(httpx.ConnectTimeout("slow")),
        lambda request: (_ for _ in ()).throw(httpx.ConnectError("no route")),
    ],
)
async def test_a_failed_check_keeps_the_last_good_answer_and_says_nothing(session_factory, caplog, handler):
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    await checker.check_once()
    checker._transport = httpx.MockTransport(handler)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        await checker.check_once()
    assert checker.latest_version == "1.2.0"
    assert [r for r in caplog.records if r.name.startswith("bacpack")] == []


async def test_a_failure_on_the_first_check_leaves_nothing(session_factory):
    checker = _checker(session_factory, lambda request: httpx.Response(500))
    await checker.check_once()
    assert checker.latest_version is None
    assert checker.checked_at is None


async def test_the_log_line_comes_once_per_newer_version(session_factory, caplog):
    answers = [_release("v1.2.0"), _release("v1.2.0"), _release("v1.3.0")]
    checker = _checker(session_factory, lambda request: httpx.Response(200, json=answers.pop(0)))
    with caplog.at_level(logging.INFO, logger="bacpack"):
        for _ in range(3):
            await checker.check_once()
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [
        f"BACpack 1.2.0 is out (installed 1.1.0): {RELEASES}/tag/v1.2.0",
        f"BACpack 1.3.0 is out (installed 1.1.0): {RELEASES}/tag/v1.3.0",
    ]


async def test_no_line_when_there_is_nothing_newer(session_factory, caplog):
    checker = _checker(session_factory, _answer(_release("v1.1.0")))
    with caplog.at_level(logging.INFO, logger="bacpack"):
        await checker.check_once()
    assert caplog.records == []


async def test_switch_off_hides_and_clears_the_result(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    await checker.check_once()
    _set_switch(session_factory, False)
    await checker.apply_switch()
    assert checker.latest_version is None
    assert checker.release_url is None
    assert checker.enabled is False


async def test_switch_on_checks_at_once(session_factory):
    _set_switch(session_factory, False)
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    await checker.apply_switch()
    assert checker.requests == []
    _set_switch(session_factory, True)
    await checker.apply_switch()
    assert len(checker.requests) == 1
    assert checker.latest_version == "1.2.0"


async def test_the_switch_defaults_to_on(session_factory):
    with session_factory() as session:
        assert get_or_create_settings(session).update_check_enabled is True
        assert session.get(ServerSettings, 1).update_check_enabled is True


async def test_the_loop_checks_after_the_first_delay_then_every_interval(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")), first_delay=0.01, interval=0.05)
    checker.start()
    try:
        for _ in range(200):
            if len(checker.requests) >= 3:
                break
            await asyncio.sleep(0.01)
        assert len(checker.requests) >= 3
    finally:
        await checker.stop()


async def test_the_loop_does_not_ask_while_the_switch_is_off(session_factory):
    _set_switch(session_factory, False)
    checker = _checker(session_factory, _answer(_release("v1.2.0")), first_delay=0.01, interval=0.02)
    checker.start()
    try:
        await asyncio.sleep(0.2)
        assert checker.requests == []
        _set_switch(session_factory, True)
        checker.poke()
        for _ in range(200):
            if checker.requests:
                break
            await asyncio.sleep(0.01)
        assert checker.requests
    finally:
        await checker.stop()


async def test_stop_ends_the_task(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")), first_delay=60, interval=60)
    checker.start()
    await checker.stop()
    assert checker.running is False


async def test_a_poke_from_another_thread_wakes_the_loop(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0")), first_delay=60, interval=60)
    checker.start()
    try:
        await asyncio.to_thread(checker.poke)
        for _ in range(200):
            if checker.requests:
                break
            await asyncio.sleep(0.01)
        assert checker.requests
    finally:
        await checker.stop()


async def test_checked_at_is_set_only_by_a_successful_check(session_factory):
    answers = [httpx.Response(500), httpx.Response(200, json=_release("v1.1.0"))]
    checker = _checker(session_factory, lambda request: answers.pop(0))
    await checker.check_once()
    assert checker.checked_at is None
    await checker.check_once()
    assert checker.checked_at is not None


async def test_a_check_in_flight_when_the_switch_goes_off_stores_and_logs_nothing(session_factory, caplog):
    checker = _checker(session_factory, lambda request: None)

    def turn_off_then_answer(request):
        checker.set_enabled(False)
        return httpx.Response(200, json=_release("v1.2.0"))

    checker._transport = httpx.MockTransport(turn_off_then_answer)
    with caplog.at_level(logging.INFO, logger="bacpack"):
        await checker.check_once()
    assert checker.latest_version is None
    assert checker.release_url is None
    assert checker.checked_at is None
    assert caplog.records == []


async def test_a_pre_release_is_not_an_update(session_factory):
    checker = _checker(session_factory, _answer(_release("v1.2.0rc1")))
    await checker.check_once()
    assert checker.latest_version is None


async def test_start_shows_a_stored_off_switch_at_once(session_factory):
    _set_switch(session_factory, False)
    checker = _checker(session_factory, _answer(_release("v1.2.0")))
    checker.start()
    try:
        assert checker.enabled is False
        assert checker.requests == []
    finally:
        await checker.stop()
