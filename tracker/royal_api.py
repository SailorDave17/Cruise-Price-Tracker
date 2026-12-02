"""Fetch layer: Royal Caribbean's public web API.

HTTP only. It knows the endpoints and the request shapes, and returns the raw
product dicts the API sends. It knows nothing about snapshots, storage or
alerting, so it can be swapped for another source without touching those.

Low-footprint rules, enforced here rather than left to callers:
  * plain `requests` only (no TLS impersonation);
  * a fixed delay before every request;
  * no retry on any 4xx. A 403/429, or a non-JSON body, raises Blocked and the
    run stops, so a block is never hammered;
  * one retry, after a pause, on a 5xx or a network error.

Request shapes are documented in NOTES.md.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import requests

API_BASE = "https://aws-prd.api.rccl.com/en/royal/web"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:159.0) "
    "Gecko/20100101 Firefox/159.0"
)
APPKEY_ENV = "RCL_WEB_APPKEY"

# Observed ceiling: the reference repo reports empty payloads above 20.
PAGE_SIZE = 12
MAX_PAGES = 50  # hard stop so a schema change can never loop for long

CATEGORIES_QUERY = (
    "query WebCategories($shipCode: ShipCodeScalar!, $sailDate: LocalDateScalar!, "
    "$regionCode: String) { categories(shipCode: $shipCode, sailDate: $sailDate, "
    "regionCode: $regionCode, filter: {limitCategoriesWithProducts: true}) "
    "{ ... on CategoryResultSuccess { categories { id name } } } }"
)

PRODUCTS_QUERY = (
    "query WebProductsByCategory($category: String!, $passengerId: String, "
    "$shipCode: ShipCodeScalar!, $sailDate: LocalDateScalar!, $reservationId: String, "
    "$pageSize: Long, $currentPage: Long, $sorting: Sorting, $filter: FilterInput, "
    "$currencyCode: String!) { products(category: $category, guestTypes: [ADULT], "
    "passengerId: $passengerId, shipCode: $shipCode, sailDate: $sailDate, "
    "reservationId: $reservationId, pageSize: $pageSize, currentPage: $currentPage, "
    "sorting: $sorting, filter: $filter, currencyIso: $currencyCode) "
    "{ ... on CommerceProductResultSuccess { commerceProducts { id title "
    "price { currency promotionalPrice shipboardPrice formattedPromotionalPrice "
    "formattedBasePrice salesUnit { code name label } } } } } }"
)


class FetchError(RuntimeError):
    """The data could not be fetched; the pull must not be trusted."""


class Blocked(FetchError):
    """The server refused us (4xx, or something that is not our JSON). Stop."""


@dataclass
class FetchStats:
    requests: int = 0
    log: list = field(default_factory=list)


class RoyalApi:
    def __init__(self, appkey: str | None = None, delay_s: float = 1.5,
                 timeout_s: float = 30.0, currency: str = "USD"):
        appkey = appkey or os.environ.get(APPKEY_ENV)
        if not appkey:
            raise FetchError(
                f"Set {APPKEY_ENV} to Royal's web AppKey "
                "(see NOTES.md - it is deliberately not stored in this repo)."
            )
        if delay_s < 1.0:
            raise ValueError("delay_s below 1.0 is not allowed (low-footprint rule)")
        self.delay_s = delay_s
        self.timeout_s = timeout_s
        self.currency = currency
        self.stats = FetchStats()
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "AppKey": appkey,
        })

    # -- transport ---------------------------------------------------------
    def _request(self, method: str, url: str, **kw) -> dict:
        for attempt in (1, 2):
            time.sleep(self.delay_s)
            self.stats.requests += 1
            try:
                r = self._session.request(method, url, timeout=self.timeout_s, **kw)
            except requests.RequestException as e:
                self.stats.log.append({"url": url, "error": repr(e)[:200]})
                if attempt == 1:
                    time.sleep(10)
                    continue
                raise FetchError(f"network error on {url}: {e}") from e

            self.stats.log.append({"url": url, "status": r.status_code,
                                   "bytes": len(r.content)})
            if 400 <= r.status_code < 500:
                raise Blocked(f"HTTP {r.status_code} on {url}: {r.text[:200]!r}")
            if r.status_code >= 500:
                if attempt == 1:
                    time.sleep(10)
                    continue
                raise FetchError(f"HTTP {r.status_code} on {url} (after one retry)")
            try:
                body = r.json()
            except ValueError:
                # A captcha or bot wall usually arrives as HTML with a 200.
                raise Blocked(f"non-JSON response from {url}: {r.text[:200]!r}")
            if isinstance(body, dict) and body.get("errors"):
                raise FetchError(f"GraphQL errors from {url}: {body['errors']!r:.300}")
            return body
        raise AssertionError("unreachable")

    def _graphql(self, operation: str, query: str, variables: dict) -> dict:
        body = self._request("POST", f"{API_BASE}/graphql", json={
            "operationName": operation, "variables": variables, "query": query,
        })
        return body.get("data") or {}

    # -- endpoints ---------------------------------------------------------
    def get_voyage(self, ship_code: str, sail_date: str) -> dict:
        """One sailing's voyage record. sail_date is YYYYMMDD."""
        body = self._request("GET", f"{API_BASE}/v3/ships/{ship_code}/voyages")
        voyages = (body.get("payload") or {}).get("voyages") or []
        for v in voyages:
            if isinstance(v, dict) and v.get("sailDate") == sail_date:
                return v
        raise FetchError(
            f"no voyage for ship {ship_code} on {sail_date} "
            f"({len(voyages)} voyages listed)"
        )

    def get_categories(self, ship_code: str, sail_date: str) -> list[dict]:
        data = self._graphql("WebCategories", CATEGORIES_QUERY,
                             {"shipCode": ship_code, "sailDate": sail_date})
        cats = ((data.get("categories") or {}).get("categories")) or []
        return [{"id": c.get("id"), "name": c.get("name")} for c in cats if c]

    def get_products(self, ship_code: str, sail_date: str, category: str,
                     day_number: int | None = None) -> list[dict]:
        """Every product in one category (optionally one itinerary day), all pages."""
        variables = {
            "category": category,
            "passengerId": "",
            "shipCode": ship_code,
            "sailDate": sail_date,
            "reservationId": "000000",
            "pageSize": PAGE_SIZE,
            "sorting": {"sortKey": "RANK", "sortKeyOrder": "ASCENDING"},
            "filter": {"includeVariantProducts": False},
            "currencyCode": self.currency,
        }
        if day_number is not None:
            variables["filter"]["dayNumber"] = [day_number]

        products: list[dict] = []
        for page in range(MAX_PAGES):
            variables["currentPage"] = page
            data = self._graphql("WebProductsByCategory", PRODUCTS_QUERY, variables)
            batch = (data.get("products") or {}).get("commerceProducts") or []
            products.extend(p for p in batch if isinstance(p, dict))
            # A short page is the last page: skip the empty terminator request.
            if len(batch) < PAGE_SIZE:
                return products
        raise FetchError(f"{category}: more than {MAX_PAGES} pages - schema change?")
