from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any, Dict, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


logger = logging.getLogger(__name__)

# Contract notes for relied-on upstream endpoints live under
# agents/contracts/upstream/.

REALM_BASE_URLS = {
    'na': 'https://api.worldofwarships.com/wows/',
    'eu': 'https://api.worldofwarships.eu/wows/',
    'asia': 'https://api.worldofwarships.asia/wows/',
}
DEFAULT_REALM = 'na'

BASE_URL = os.getenv(
    "WG_API_BASE_URL", REALM_BASE_URLS[DEFAULT_REALM])
APP_ID = os.getenv("WG_APP_ID")
REQUEST_TIMEOUT_SECONDS = int(os.getenv("WG_REQUEST_TIMEOUT_SECONDS", "20"))
RETRY_TOTAL = int(os.getenv("WG_API_RETRY_TOTAL", "2"))
# Extra attempts, each on a FRESH connection, when WG answers 407
# INVALID_IP_ADDRESS. See _fetch_payload.
INVALID_IP_RETRIES = int(os.getenv("WG_INVALID_IP_RETRIES", "6"))


@lru_cache(maxsize=1)
def _get_session() -> requests.Session:
    session = requests.Session()
    retries = Retry(
        total=RETRY_TOTAL,
        connect=RETRY_TOTAL,
        read=RETRY_TOTAL,
        status=RETRY_TOTAL,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "battlestats/1.0",
        "Accept": "application/json",
    })
    return session


def get_base_url(realm: str = DEFAULT_REALM) -> str:
    return REALM_BASE_URLS.get(realm, REALM_BASE_URLS[DEFAULT_REALM])


def _is_invalid_ip(payload: Any) -> bool:
    if not isinstance(payload, dict) or payload.get("status") == "ok":
        return False
    return (payload.get("error") or {}).get("message") == "INVALID_IP_ADDRESS"


def _fetch_payload(url: str, params: Dict[str, Any], clean_endpoint: str) -> Any:
    """GET + JSON-decode one WG call. Raises exactly what a bare
    ``session.get`` / ``raise_for_status`` / ``.json()`` would.

    Retries 407 INVALID_IP_ADDRESS on a fresh connection. Measured
    2026-12-02 (onset 2026-11-26): the ASIA edge answered ~63% of new
    connections with INVALID_IP_ADDRESS, reporting our source as a
    carrier-NAT address inside WG's own network (100.66.108.59) instead
    of the droplet. The verdict is PER CONNECTION and fully sticky: 8 of
    8 requests on one keep-alive connection share it. Our pooled session
    therefore turned one bad draw into an unbroken run of failures (asia
    floor wg_failed ~96%, recapture aborting on 10 consecutive chunks).
    Dropping the pool and redrawing is the only retry that can succeed;
    a good connection then stays pooled, so the steady-state cost is
    small. A genuine whitelist mismatch costs INVALID_IP_RETRIES extra
    calls and then surfaces unchanged.
    """
    from warships.api.rate_limiter import acquire as _wg_rate_limit_acquire

    attempt = 0
    while True:
        response = _get_session().get(
            url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        payload = response.json()
        if not _is_invalid_ip(payload):
            if attempt:
                logger.warning(
                    "WG INVALID_IP_ADDRESS on '%s' cleared on fresh "
                    "connection (retry %d)", clean_endpoint, attempt)
            return payload
        if attempt >= INVALID_IP_RETRIES:
            return payload
        attempt += 1
        # Session.close() clears the adapters' pools; the session itself
        # stays usable and reconnects on the next request.
        _get_session().close()
        _wg_rate_limit_acquire()


def _request_api_payload(endpoint: str, params: Dict[str, Any], realm: str = DEFAULT_REALM) -> Optional[Dict[str, Any]]:
    if not APP_ID:
        logger.error("WG_APP_ID environment variable is not set")
        return None

    clean_endpoint = endpoint.lstrip("/")
    clean_params = {key: value for key,
                    value in params.items() if value is not None}
    clean_params.setdefault("application_id", APP_ID)

    base_url = get_base_url(realm)

    # Global WG rate limit (shared across all worker processes + request
    # threads via Redis). No-op when disabled / no Redis / on error.
    from warships.api.rate_limiter import acquire as _wg_rate_limit_acquire
    _wg_rate_limit_acquire()

    try:
        payload = _fetch_payload(
            base_url + clean_endpoint, clean_params, clean_endpoint)
    except requests.RequestException as error:
        logger.error("HTTP request failed for endpoint '%s': %s",
                     clean_endpoint, error)
        return None
    except ValueError as error:
        logger.error("Invalid JSON from endpoint '%s': %s",
                     clean_endpoint, error)
        return None

    if not isinstance(payload, dict):
        logger.error(
            "Unexpected non-dict API response for endpoint '%s'", clean_endpoint)
        return None

    if payload.get("status") != "ok":
        logger.error("Error in response for endpoint '%s': %s",
                     clean_endpoint, payload)
        return None

    data = payload.get("data")
    if data is None:
        logger.error("Missing data payload for endpoint '%s'", clean_endpoint)
        return None

    return payload


def make_api_request(endpoint: str, params: Dict[str, Any], realm: str = DEFAULT_REALM) -> Optional[Any]:
    payload = _request_api_payload(endpoint, params, realm=realm)
    if payload is None:
        return None
    return payload.get("data")


def make_api_request_with_meta(endpoint: str, params: Dict[str, Any], realm: str = DEFAULT_REALM) -> Optional[Dict[str, Any]]:
    payload = _request_api_payload(endpoint, params, realm=realm)
    if payload is None:
        return None

    return {
        "data": payload.get("data"),
        "meta": payload.get("meta") or {},
    }


def make_api_request_typed(endpoint: str, params: Dict[str, Any], realm: str = DEFAULT_REALM):
    """Like make_api_request but returns (data, error_code).

    error_code is:
      - None on success
      - The WG error message string (e.g. "INVALID_ACCOUNT_ID") on API-level error
      - "TRANSPORT_ERROR" on HTTP/network/JSON failure
    Callers can use the error_code to distinguish poison-batch failures from
    transient failures and respond accordingly.
    """
    if not APP_ID:
        logger.error("WG_APP_ID environment variable is not set")
        return None, "TRANSPORT_ERROR"

    clean_endpoint = endpoint.lstrip("/")
    clean_params = {key: value for key, value in params.items() if value is not None}
    clean_params.setdefault("application_id", APP_ID)
    base_url = get_base_url(realm)

    # Global WG rate limit (shared across all worker processes + request
    # threads via Redis). No-op when disabled / no Redis / on error.
    from warships.api.rate_limiter import acquire as _wg_rate_limit_acquire
    _wg_rate_limit_acquire()

    try:
        payload = _fetch_payload(
            base_url + clean_endpoint, clean_params, clean_endpoint)
    except requests.RequestException as error:
        logger.error("HTTP request failed for endpoint '%s': %s", clean_endpoint, error)
        return None, "TRANSPORT_ERROR"
    except ValueError as error:
        logger.error("Invalid JSON from endpoint '%s': %s", clean_endpoint, error)
        return None, "TRANSPORT_ERROR"

    if not isinstance(payload, dict):
        logger.error("Unexpected non-dict API response for endpoint '%s'", clean_endpoint)
        return None, "TRANSPORT_ERROR"

    if payload.get("status") != "ok":
        err = (payload.get("error") or {}).get("message") or "UNKNOWN_ERROR"
        logger.error("Error in response for endpoint '%s': %s", clean_endpoint, payload)
        return None, err

    return payload.get("data"), None
