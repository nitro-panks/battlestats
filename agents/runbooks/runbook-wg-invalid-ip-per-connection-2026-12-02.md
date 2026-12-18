# Runbook: WG `407 INVALID_IP_ADDRESS` is a per-connection verdict (2026-12-02)

**Status:** mitigated in the WG client (`server/warships/api/client.py`, `_fetch_payload`). The upstream fault is Wargaming's and was still present when this was written.

## Symptom

Ops alerts from 2026-11-27 through 2026-12-02, almost all on asia: `recapture_aborted:asia` (`last err=INVALID_IP_ADDRESS`), `obs_low_coverage:asia`, `obs_low_distinct_productive:asia`, and finally `snapshot_stale:crawl-yield:asia`. Floor journal tally, asia, per day: `wg_failed` 580k to 750k against `completed` 23k to 31k (roughly 96% lost); eu `wg_failed=0` throughout.

## Cause

Onset 2026-11-26. The asia API edge (`api.worldofwarships.asia`, one A record, `95.85.74.209`) answers a share of **new connections** with:

```json
{"status":"error","error":{"code":407,"message":"INVALID_IP_ADDRESS","field":"application_id","value":"100.66.108.59"}}
```

`100.66.108.59` is in `100.64.0.0/10` (carrier-grade NAT): an address inside WG's network, not our droplet (`45.55.66.19`, verified the same day). Some backend behind their load balancer checks the application's IP whitelist against a proxy hop instead of the client address. The HTTP status is 200; the 407 lives in the JSON.

Measured from the droplet on 2026-12-02:

- 30 fresh connections: 19 error, 11 ok (63% bad).
- 6 connections carrying 8 keep-alive requests each: every connection was 8/8 ok or 8/8 error. **The verdict is fixed for the life of the connection.**
- na and eu: 0 errors.

Our client holds one pooled `requests.Session` per process. One bad draw therefore became an unbroken run of failures until the server closed the connection, which is why the recapture sweep hit 10 consecutive unproductive chunks and why the floor lost far more than 63%.

## Mitigation

`_fetch_payload` treats `INVALID_IP_ADDRESS` as a reason to call `Session.close()` (clears the pool; the session stays usable) and retry on a fresh connection, at most `WG_INVALID_IP_RETRIES` times (code default 6; not pinned in prod as of 2026-12-02), taking one rate-limit token per attempt. At 63% bad, seven draws succeed about 96% of the time; a good connection then stays pooled, so the steady-state extra call volume is small. Every other WG error and every success takes the old path untouched.

A recovered call logs `WG INVALID_IP_ADDRESS on '<endpoint>' cleared on fresh connection (retry N)`. Count those to see whether the upstream fault persists.

### Two WG request paths, and v5.13.7 patched the wrong one first

`server/warships/clan_crawl.py::_api_get` is a second WG client. It carries the bulk traffic: the observation floor, recapture, the active-player snapshot and the clan crawl all reach WG through it, and it logs `API error for <endpoint>` (the `api/client.py` path logs `Error in response for endpoint`). It used a bare `requests.get`, so every call drew a fresh connection and failed independently at 63%; a `clans/list/` page's 4 attempts all failed 16% of the time, which no multi-page asia pass survives. v5.13.7 patched only `api/client.py`, and the 22:00 UTC asia crawl aborted again on page 13. v5.13.8 routes `_api_get` through the same `_fetch_payload`, which also gives it a pooled connection for the first time. **Read the log message to know which path failed before concluding a fix did or did not work.**

## If it fires again

1. Probe before reading any sweep: `curl` the asia `encyclopedia/info/` endpoint 20 times with the prod `WG_APP_ID` and tally `status`. The `value` field in the error names the address WG believed it saw.
2. If `value` is our real egress IP, this runbook does not apply: the application's whitelist at developers.wargaming.net is wrong. That is an operator action.
3. If every fresh connection fails, retries cannot help. The operator-side levers are to add the reported address to the application whitelist, or to report the fault to WG.
4. A cheap probe returning ok does not clear a pooled worker: restart is unnecessary after this fix, but before it a worker could hold a bad connection for minutes.

## Verification

Tests: `server/warships/tests/test_api_client_invalid_ip_retry.py`. Live: 60 calls through the close-and-retry loop against asia returned 60 ok; 6 fresh sessions without it returned 30 of 60.

## Addendum 2026-12-18: the redraw loop needed a deadline on request threads (v5.13.12)

The retry above is unbounded in time: up to seven draws per call, each allowed the 20s `WG_REQUEST_TIMEOUT_SECONDS` and three adapter attempts. That is acceptable in a Celery task and not on a gunicorn request thread. On 2026-12-16, 10:16-16:01 UTC, WG answered `INVALID_IP_ADDRESS` on all three realms (144 occurrences in the gunicorn journal against 1-2 on each neighbouring day). The first-visit path in `PlayerViewSet.get_object` makes four or more sequential WG calls (`account/list`, `account/info`, `clans/accountinfo`, `ships/badges`); 19 such requests exceeded the 25s gunicorn timeout and returned empty-body 500s. Every stack ended in an SSL socket read inside `_fetch_payload`: 9 in `ships/badges`, 9 in `clans/accountinfo`, 1 in `account/info`. The ops digest fired `gunicorn_worker_timeouts` on 12-16 (2) and 12-17 (17); both mails are this one episode.

Remedy: `wg_request_budget()` in `server/warships/api/client.py`, entered by `get_object`. Default 12s (`WG_REQUEST_THREAD_BUDGET_SECONDS`). Within it the per-call timeout is clamped to the time remaining, the adapter does not retry, and the redraw loop stops at the deadline. An exhausted budget surfaces as `requests.Timeout`, which callers already treat as "upstream returned no data". Background paths are untouched.

How to read a recurrence: `gunicorn_worker_timeouts` with `/api/player/<name>/` paths should no longer follow a WG episode. If it does, read the killed worker's stack; a frame outside `warships/api/client.py` means a different blocker, and a frame inside it means a WG call site that is not under a budget.

