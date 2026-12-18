"""WG 407 INVALID_IP_ADDRESS is a per-connection verdict (2026-12-02):
the client must drop its pool and redraw rather than reuse the connection."""
from unittest.mock import MagicMock, patch

from warships.api import client

BAD = {"status": "error", "error": {
    "code": 407, "message": "INVALID_IP_ADDRESS", "value": "100.66.108.59"}}
OK = {"status": "ok", "data": {"x": 1}, "meta": {"count": 1}}
OTHER = {"status": "error", "error": {"code": 504, "message": "SOURCE_NOT_AVAILABLE"}}


def _session(payloads):
    session = MagicMock()
    responses = []
    for payload in payloads:
        response = MagicMock()
        response.json.return_value = payload
        responses.append(response)
    session.get.side_effect = responses
    return session


def _run(payloads, fn=client.make_api_request_typed):
    session = _session(payloads)
    with patch.object(client, "APP_ID", "k"), \
            patch.object(client, "_get_session", return_value=session), \
            patch("warships.api.rate_limiter.acquire") as acquire:
        result = fn("account/info/", {"account_id": 1}, realm="asia")
    return result, session, acquire


def test_invalid_ip_retries_on_fresh_connection_until_ok():
    result, session, acquire = _run([BAD, BAD, OK])
    assert result == ({"x": 1}, None)
    assert session.get.call_count == 3
    assert session.close.call_count == 2
    # one rate-limit token per attempt
    assert acquire.call_count == 3


def test_invalid_ip_surfaces_unchanged_after_bounded_retries():
    result, session, _ = _run([BAD] * (client.INVALID_IP_RETRIES + 1))
    assert result == (None, "INVALID_IP_ADDRESS")
    assert session.get.call_count == client.INVALID_IP_RETRIES + 1


def test_other_errors_and_success_are_not_retried():
    result, session, _ = _run([OTHER])
    assert result == (None, "SOURCE_NOT_AVAILABLE")
    assert session.get.call_count == 1
    assert session.close.call_count == 0

    result, session, _ = _run([OK])
    assert result == ({"x": 1}, None)
    assert session.get.call_count == 1


def test_untyped_path_retries_too():
    result, session, _ = _run([BAD, OK], fn=client.make_api_request)
    assert result == {"x": 1}
    assert session.close.call_count == 1


def test_clan_crawl_api_get_shares_the_retrying_fetch():
    """clan_crawl._api_get carries the floor, recapture and crawl traffic;
    v5.13.7 patched only api.client and left this path on bare requests.get."""
    from warships import clan_crawl

    session = _session([BAD, BAD, OK])
    with patch.object(client, "_get_session", return_value=session), \
            patch("warships.api.rate_limiter.acquire"):
        body = clan_crawl._api_get("clans/list/", {"page_no": 1},
                                   realm="asia", request_delay=0)
    assert body == OK
    assert session.get.call_count == 3
    assert session.close.call_count == 2


# --- wg_request_budget: a wall-clock ceiling for request threads (2026-12-16)

def _budget_run(payloads, seconds):
    session = _session(payloads)
    with patch.object(client, "APP_ID", "k"), \
            patch.object(client, "_get_budget_session", return_value=session), \
            patch.object(client, "_get_session") as unbudgeted, \
            patch("warships.api.rate_limiter.acquire"), \
            client.wg_request_budget(seconds):
        result = client.make_api_request(
            "account/info/", {"account_id": 1}, realm="asia")
    return result, session, unbudgeted


def test_budget_clamps_timeout_and_uses_the_no_retry_session():
    result, session, unbudgeted = _budget_run([OK], seconds=5)
    assert result == {"x": 1}
    unbudgeted.assert_not_called()
    connect, read = session.get.call_args.kwargs["timeout"]
    assert connect <= client.BUDGET_CONNECT_TIMEOUT_SECONDS
    assert 0 < read <= 5


def test_exhausted_budget_fails_fast_without_touching_the_network():
    result, session, _ = _budget_run([OK], seconds=0)
    assert result is None
    session.get.assert_not_called()


def test_invalid_ip_redraws_stop_at_the_deadline():
    session = _session([BAD] * 10)
    clock = iter([0.0, 1.0, 2.0, 99.0, 99.0, 99.0])
    with patch.object(client, "APP_ID", "k"), \
            patch.object(client, "_get_budget_session", return_value=session), \
            patch("warships.api.rate_limiter.acquire"), \
            patch.object(client.time, "monotonic", side_effect=lambda: next(clock)), \
            client.wg_request_budget(10):
        result = client.make_api_request(
            "account/info/", {"account_id": 1}, realm="asia")
    assert result is None
    assert session.get.call_count == 2


def test_budget_is_scoped_and_nested_blocks_keep_the_earlier_deadline():
    assert client._budget_remaining() is None
    with client.wg_request_budget(5):
        with client.wg_request_budget(500):
            assert client._budget_remaining() <= 5
    assert client._budget_remaining() is None


def test_unbudgeted_calls_keep_the_retrying_session_and_flat_timeout():
    result, session, _ = _run([OK])
    assert session.get.call_args.kwargs["timeout"] == client.REQUEST_TIMEOUT_SECONDS
