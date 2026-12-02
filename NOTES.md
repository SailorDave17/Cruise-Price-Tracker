# Feasibility notes — Royal Caribbean add-on price data path

Phase 1 of a feasibility test, run 2026-12-01. Everything below was **measured** by running the
code unless it is marked *unverified*.

- Reference: [jdeath/CheckRoyalCaribbeanPrice](https://github.com/jdeath/CheckRoyalCaribbeanPrice) at
  `bbd1f9b` (2026-10-30), file `BrowseRoyalCaribbeanPrice.py`, read in full (1,829 lines).
- Test sailing: Star of the Seas (`ST`), 2027-02-21, 7 nights, "7 Night Eastern Caribbean & Perfect
  Day", package code `ST07E490`.
- No Royal Caribbean account or login was used at any point.

## Result

| Question | Answer |
|---|---|
| Add-on prices returned? | **Yes.** 15 categories and 331 unique product IDs, with prices in USD |
| Cabin fares returned? | **Yes.** Cheapest per class for 2 adults: Interior 3061.84, Ocean View 3141.84, Balcony 4025.84, Suite 10401.84 USD |
| Plain `requests` works? | **Yes.** The full pull was 84 requests, all HTTP 200 |
| `curl_cffi` needed? | **No, not from this IP.** A 5-call probe through each stack gave the same status, byte count and item count on every call |
| Requests per full sailing (reference script) | **84**, of which 75 are product pages |
| Blocks, 429s, captchas | None across the 94 requests sent (84 for the pull, plus 10 for the probe) |

**Caveat that matters for hosting:** the reference repo adopted curl_cffi because *some* IPs and
systems got `403 Access Denied` without it (its issue #64). This test ran from a residential IP.
A server on a cloud or datacenter IP is the likelier case to be blocked, and it is **untested**.

## Corrections to the original summary

| Summary said | Code actually does |
|---|---|
| One app key | **Two.** A web key for `aws-prd.api.rccl.com` (line 39) and a mobile key for `api.rccl.com/en/royal/mobile/graphql` (line 36). The mobile endpoint is only used for dining-room menus |
| Ships → voyages → categories → products | Also `GET /v3/ships/{ship}/sailDate/{yyyymmdd}` (itinerary and ports), `GET /v3/products?sailingID=` (free onboard activities, paged by 200), and two mobile GraphQL calls (`MobileAppPLPVenues`, `MobileAppMenuDetails`) |
| Cabin fares come from `room-selection/type-and-subtype` | Correct, but it is **not a JSON API**. It returns a React Server Components payload (`text/x-component`, ~200 KB). The script cuts a `"rooms": [...]` array out of the raw text by counting brackets. The price is `invoice.total` of the cheapest subtype per class, for an occupancy of 2 adults (hardcoded) |
| Uses curl_cffi when installed | Mostly. The `room-selection` call deliberately **opts out** of impersonation (its issue #88: that call misbehaves under curl_cffi on some networks). curl_cffi impersonates Chrome's TLS fingerprint while the script sends a **Firefox** User-Agent, a mismatch a bot detector could notice |
| Products paged | `pageSize: 12`. A code comment says above 20 returns empty payloads (*unverified*). Pages start at `currentPage: 0` and stop at the first empty page, up to 100 pages. **There is no delay between requests**; retries back off 2 s and 4 s on 5xx only |
| Shore excursions per day | Correct: `dayNumber` = 1 … duration+1, so 8 day-queries for a 7-night sailing |

Script quirks hit during the run:

- `-d` must match the date **as the OS locale renders it** (`%x`). On this Windows machine that is
  `2/21/2027`, so `-d 02/21/2027` does not match. Run used `-d 2/21/2027 -c USD`.
- It ends with an `input()` prompt that throws `EOFError` when stdin is not a real terminal. All
  work had finished by then.

## Request budget for one sailing (measured)

| Call | Count | Needed for a price tracker? |
|---|---|---|
| `GET /v2/ships` | 1 | Once ever (ship codes are stable), not per pull |
| `GET /v3/ships/{ship}/voyages` | 1 | Only to get `voyageCode` for cabin fares |
| `GET /v3/ships/{ship}/sailDate/{date}` | 1 | No (port names only) |
| `GET room-selection/type-and-subtype` | 1 | Cabin fares only |
| `WebCategories` | 1 | Yes |
| `WebProductsByCategory` | 75 | Yes. 22 of the 75 were empty "end of list" pages, and shore excursions took 23 of them |
| `GET /v3/products` (activities) | 2 | No (free activities, returned none) |
| Mobile GraphQL (menus) | 2 | No |

A trimmed add-on pull is about **76 requests**. Stopping as soon as a page returns fewer than 12
items removes most of the 22 empty pages. **Measured in Phase 2: 56 requests** (1 voyages, 1
categories, 54 product pages). It found every product ID the reference run found, and every price
present in both runs agreed.

Elapsed time was about 141 s of server time plus the 1.5 s harness delay per call. Total transfer
was about 1.8 MB, of which the cabin page alone is about 200 KB.

## Exact request shapes that worked

Common headers for every `aws-prd.api.rccl.com` call:

```
User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:159.0) Gecko/20100101 Firefox/159.0
Accept: application/json
AppKey: <APPKEY_WEB — see reference repo BrowseRoyalCaribbeanPrice.py line 39>
```

The key is not copied here on purpose: it is Royal's web key, and it should not be republished
from this repo. Read it from the reference source or from config.

### 1. Ships

```
GET https://aws-prd.api.rccl.com/en/royal/web/v2/ships?sort=name
→ payload.ships[] { shipCode, name }       (48 ships; Star of the Seas = "ST")
```

### 2. Voyages

```
GET https://aws-prd.api.rccl.com/en/royal/web/v3/ships/ST/voyages
→ payload.voyages[] { sailDate "20270221", duration 7, voyageCode "07E490", voyageDescription }
   (101 voyages)
```

### 3. Categories

```
POST https://aws-prd.api.rccl.com/en/royal/web/graphql
{
  "operationName": "WebCategories",
  "variables": { "sailDate": "20270221", "shipCode": "ST" },
  "query": "query WebCategories($shipCode: ShipCodeScalar!, $sailDate: LocalDateScalar!, $regionCode: String) { categories(shipCode: $shipCode, sailDate: $sailDate, regionCode: $regionCode, filter: {limitCategoriesWithProducts: true}) { ... on CategoryResultSuccess { categories { id name } } } }"
}
→ data.categories.categories[] { id, name }
```

The 15 category ids returned for the test sailing were `beverage`, `shorex`, `cococay`, `dining`,
`internet`, `packages`, `key`, `roomdelivery`, `spa`, `onboardactivities`, `preandpost`,
`celebrations`, `show`, `photoPackage` and `gifts`.

### 4. Products (paged)

```
POST https://aws-prd.api.rccl.com/en/royal/web/graphql
{
  "operationName": "WebProductsByCategory",
  "variables": {
    "category": "beverage",
    "passengerId": "",
    "shipCode": "ST",
    "sailDate": "20270221",
    "reservationId": "000000",
    "pageSize": 12,
    "currentPage": 0,
    "sorting": { "sortKey": "RANK", "sortKeyOrder": "ASCENDING" },
    "filter": { "includeVariantProducts": false },          // shorex adds "dayNumber": [N]
    "currencyCode": "USD"
  },
  "query": "query WebProductsByCategory($category: String!, $passengerId: String, $shipCode: ShipCodeScalar!, $sailDate: LocalDateScalar!, $reservationId: String, $pageSize: Long, $currentPage: Long, $sorting: Sorting, $filter: FilterInput, $currencyCode: String!) { products(category: $category, guestTypes: [ADULT], passengerId: $passengerId, shipCode: $shipCode, sailDate: $sailDate, reservationId: $reservationId, pageSize: $pageSize, currentPage: $currentPage, sorting: $sorting, filter: $filter, currencyIso: $currencyCode) { ... on CommerceProductResultSuccess { commerceProducts { id title variantOptions { code name } price { currency promotionalPrice shipboardPrice formattedPromotionalPrice formattedBasePrice formattedDailyPrice formattedPromoDailyPrice salesUnit { code name label } } } } } }"
}
→ data.products.commerceProducts[] — the end of the list is {"data":{"products":{}}} (24 bytes, HTTP 200)
```

The reference script also sends `includeFilterInfo: false` and `includeIfABexperience: false` in
`variables`. The query does not declare either, and the probe worked without them.

Price precedence used by the reference: `formattedPromotionalPrice`, then `formattedBasePrice`,
then `shipboardPrice`. It treats 0 as "no price".

### 5. Cabin fares (RSC page)

```
GET https://www.royalcaribbean.com/room-selection/type-and-subtype
    ?packageCode=ST07E490&sailDate=2027-02-21&country=USA&selectedCurrencyCode=USD&shipCode=ST
    &cabinClassType=INTERIOR&roomIndex=0&r0a=2&r0c=0&r0b=n&r0r=n&r0s=n&r0q=n&r0t=n
    &r0d=INTERIOR&r0D=y&rgVisited=true&r0C=y
Headers: User-Agent (as above), Accept: text/x-component, Accept-Language: en-US,en;q=0.9, RSC: 1
(no AppKey)
→ text/x-component; find "rooms":[ … ] → rooms[0].options.stateroomTypes[] { name,
   stateroomSubtypes[].pricing.invoice.total }
```

Whether `invoice.total` includes taxes and port fees is *unverified*.

## Fragility

1. **The app keys are hardcoded copies of Royal's own.** If Royal rotates the web key, every call
   fails until someone extracts the new one from royalcaribbean.com. This is also the most
   legally visible part: it uses a key that was issued to Royal's front-end.
2. **The cabin fares depend on scraping Next.js RSC output.** The `rooms` array is cut out of a
   streaming component payload by counting brackets. Any front-end deploy can move or reshape it,
   and the reference repo's own history shows it moved before (it used a `cruiseSearch` graph
   until that stopped working).
3. **The GraphQL schema is private and undocumented.** The page-size ceiling (12; above 20 said to
   return empty) and the empty-object end-of-list are observed behaviour, not a contract. A schema
   change probably fails *silently* as empty data rather than as an error. Because of that, a
   poller must treat "0 products" as suspect, never as "everything sold out" or "price dropped".
4. **IP-dependent blocking.** It worked without impersonation here, but the reference repo
   documents 403s from some IPs. Cloud hosting is untested and is the likeliest place for it to
   break.
5. **Data quirks a diff must handle:**
   - 86 of the 331 product IDs appear in more than one category. Bundles such as Party Big Package
     (`Y8ZH`) are listed under beverage, cococay, internet and packages. Snapshots need to key on
     product id, not on category plus id.
   - Variant options (WiFi for 2–4 devices, larger water deliveries) come back **without a price**
     when `includeVariantProducts` is false.
   - `salesUnit` labels come **from the API itself**: Party Big Package `Y8ZH` returns
     `formattedBasePrice: "$713.93"` with `salesUnit {code: perDay, label: "Adult Per Day"}`. That
     seems high for a per-day price. *Unverified*: compare against the website before showing
     users a per-day figure.
   - A product can carry both a promotional and a base price. For example, the Deluxe Beverage
     Package `3222` has promo `$73.99` and base `$115.00`. The snapshot stores the effective price
     (promo first) and keeps the raw price object.
   - **Prices go null.** See "Null prices" below.
   - Prices are the public adult price (`guestTypes: [ADULT]`), not a booked guest's price, which
     can be lower.
6. **No observed rate limit**, but nothing pushed it. The longest server time per call was about
   3.7 s, and that was on shore-excursion pages.

## Null prices (measured in Phase 2)

Sometimes the API returns `price: []` (no price object) for a listed product. Three separate
behaviours were seen:

- **Permanently unpriced.** Detox Acupuncture (`1003714`) and Stop Smoking Acupuncture
  (`1003715`) had no price in all three runs.
- **Priced, then null.** 17 products, mostly spa plus `33PL`–`33PS`, were priced in the reference
  run and null in the Phase 2 pull about an hour later.
- **Depends on how it is queried.** `ZH01` (Thrill Waterpark) is priced when fetched under
  `shorex` for day 2 and null under `cococay`.

**The trimmed query is not the cause.** On spa page 8, the two null products stayed null under
the reference's full query (extra price fields, `variantOptions`, the two undeclared variables)
and again on a repeat request.

Design consequences, built into Phase 2:

- A null price means **unknown**. It is never zero, and never a price change.
- A product listed under several categories takes its price from whichever listing has one.
- The diff reports price lost or gained separately from drops and rises, so an alert never fires
  on it.

Not yet known: how often this happens, and whether a price that drops out comes back on the next
pull. Answering that needs repeated pulls over days.

## Phase 2: minimal poller (built 2026-12-01)

```
tracker/royal_api.py   fetch layer: HTTP only, endpoints and request shapes
tracker/snapshot.py    storage: normalize raw products, read/write JSON snapshots
tracker/poll.py        CLI: one sailing -> one timestamped snapshot
tracker/diff.py        CLI: two snapshots -> price changes
tracker/watch.py       scheduled observation: pull + diff + log, with a stop file on a block
tests/test_offline.py  20 tests, no network
```

Usage:

```
pip install -r requirements.txt
export RCL_WEB_APPKEY=...      # Royal's web key, see reference repo line 39; never commit it
python -m tracker.poll --ship ST --date 2027-02-21          # writes snapshots/ST_2027-02-21_<utc>.json
python -m tracker.diff snapshots/OLD.json snapshots/NEW.json [--json]
python -m unittest discover -s tests -t .
```

The fetch layer enforces the low-footprint rules itself rather than trusting callers:

- plain `requests` only;
- a delay of at least 1.0 s (default 1.5 s) before every request;
- a stop at the first short page;
- a hard limit of 50 pages per category;
- **no retry on any 4xx**;
- one retry after 10 s on a 5xx or a network error;
- a 200 response that is not JSON (an HTML bot wall) is treated as blocked.

A blocked run exits 3 and writes nothing.

Poller exit codes are 0 (complete), 1 (written with warnings), 2 (fetch failed) and 3 (blocked).
A category listed but returning 0 products marks the snapshot `complete: false`. The diff then
does not report missing products as "removed", because it cannot tell gone from not fetched.

Diff exit codes are 0 (no price change), 1 (changes) and 2 (not comparable: a different ship,
date or currency).

Phase 2's first live pull: 368 products (322 priced) across 15 categories, 56 requests, no
warnings.

Proving the tests can fail: six mutations, each with its red count predicted first (the
cross-category price merge, the short-page stop, suppressing "removed" when a snapshot is partial,
4xx handling, the watch stop file, and loading the previous snapshot before the write). All six
came out as predicted. The last one is a real bug that writing the test exposed: two runs in the
same second share a filename, so reading the previous snapshot after the write diffed the new pull
against itself. The 4xx mutation first passed **green**: the
test's 403 had an HTML body, so the non-JSON check caught it by another route. The test now sends
JSON-bodied 403 and 429 responses.

Requests sent in Phase 2: 56 for the pull, plus 11 for the null-price probes.

## Multi-day watch (Dec 2–6, 2026)

The aim is to measure how often prices actually change, and whether a price that goes null comes
back, before building a UI on top of either. This was the owner's choice after Phase 2, as was
running the poller on the home machine rather than a cloud IP.

- Windows Task Scheduler task **`CruisePriceWatch`**: daily at 09:15, Dec 2 to Dec 6. It runs late
  if the PC was off, and expires by itself after Dec 6. It runs
  `.venv\Scripts\pythonw.exe -m tracker.watch --ship ST --date 2027-02-21` in this folder, which is
  about 56 requests a day.
- `tracker/watch.py`: one pull, then a diff against the previous snapshot. It appends one JSON line
  to `snapshots/watch-log.jsonl` and a human line to `snapshots/watch.log`. If Royal blocks a pull
  it writes `snapshots/BLOCKED`, and **every later run refuses to send a request** until a person
  deletes that file.
- The key is in `.env` (gitignored) and is read only when `RCL_WEB_APPKEY` is unset.
- Launch proven on 2026-12-01 with no request sent: a test `BLOCKED` file was in place, the task
  was started by hand, and it logged `REFUSED` with exit code 3. That is the first line of
  `watch.log`. The test file was then removed.
- Baseline caveat: the Dec 1 snapshot was built before the priced-copy-beats-null merge fix. Dec 2's
  "newly priced" list may include a few cross-category items for that reason alone.
- To stop early: `Unregister-ScheduledTask -TaskName CruisePriceWatch`.

To read the result:

```
python -c "import json;[print(r['fetched_at'],r['priced'],len(r.get('price_drops',[])),len(r.get('price_rises',[])),len(r.get('now_unpriced',[])),len(r.get('newly_priced',[]))) for r in map(json.loads,open('snapshots/watch-log.jsonl'))]"
```

## How this was measured

- A wrapper monkeypatched `Session.request` in both stacks to log every call (method, host, path,
  GraphQL operation, category, page, day, status, bytes, latency) and to sleep 1.5 s before each.
  It then ran the unmodified reference script with curl_cffi disabled. Two separate venvs kept the
  stacks apart: one had only `requests`, the other had `curl_cffi` 0.17.0.
- A 5-call probe (ships, voyages, categories, one beverage page, cabin page) then ran once per
  stack.
- Python 3.13, Windows 11, residential connection.
