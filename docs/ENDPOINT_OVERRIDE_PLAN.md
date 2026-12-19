# Making the venue endpoint real: the plan, the rules, and what it costs

Status: **proposal, awaiting review.** No code in this repository is changed by this document. The first commit
that implements it must be reviewed against these rules, not against the prose here alone: the rules are the
deliverable, and line anchors are measurements taken at `fd20b36`. Round 1 of the review returned **DISAGREE**: the
data-host asymmetry was raised and cleared as non-blocking, and two things were held to need fixing first --
credentials crossing an origin (now **R4**) and a trading client the change list had missed (now **§4.5**). Both
are in this revision; §8 records how its three decisions were settled.

Owner instruction, 2026-12-19 UTC, rendered from his Chinese: *"isn't that our code's problem? I give you an
endpoint, you should use it -- inventing a rule that makes it unusable is on us."* He is right about the root
cause, and it is a defect this repository already carries a number for.

## 1. The defect this closes

Register entry **F-8** says the documented base-url switch is decorative. Measured again at `fd20b36`:

- `src/config.py:90-96` declares `live_base_url` / `paper_base_url` with correct defaults, and pydantic's
  `env_prefix="ALPACA_"` means `ALPACA_PAPER_BASE_URL` really does populate them;
- `src/veda/adapters/factory.py:31-36` drops `credentials.base_url` -- the adapter is built from
  `api_key`, `api_secret`, `paper` only;
- the adapter picks its host from a class constant and the `paper` flag
  (`src/veda/adapters/alpaca_adapter.py:111-115`, `:458-459`), and hands the trading calls to `alpaca-py`'s
  `TradingClient`, which is constructed with its own `api_version="v2"` and its own host
  (`alpaca/trading/client.py:78-84` in 0.45.0) -- though it **accepts a `url_override`**, which nothing here
  passes;
- the historical data client is constructed the same way and also accepts a `url_override` we never pass.

So there are two base-url claims (the config field, and now the credential file's `endpoint`) and zero consumers.
A claim nothing reads is worse than no claim: it teaches a reader that filling it changes something. That is what
the owner hit -- twice -- and it is his complaint.

## 2. The decision

**The trading endpoint the operator writes becomes the endpoint the code dials, and F-8 is closed by giving the
value consumers rather than by deleting it.** One rule-set, applied at one place in `src/` and mirrored in the
devkit loader:

- **R1 -- the value is used, after normalisation.** Trim whitespace and a trailing `/`; require the `https://`
  scheme; **strip a trailing `/v2` path segment**; reject userinfo, a port, or any remaining path. His
  `https://paper-api.alpaca.markets/v2` is therefore not refused -- it is normalised to
  `https://paper-api.alpaca.markets`, because both consumers append their own version segment
  (`alpaca_adapter.py:458-459` and the SDK's `api_version="v2"`).
- **R2 -- the host has to be one of the venue's own trading hosts, and it has to match the money class the
  profile declared.** `paper` accepts `paper-api.alpaca.markets`, `live` accepts `api.alpaca.markets`; anything
  else is refused. This is not a typo guard, and it is the one place where "use whatever I typed" cannot be
  honoured: every request carries `APCA-API-KEY-ID` and `APCA-API-SECRET-KEY` in headers, so an unrecognised host
  means the pair is mailed to a stranger. The refusal that survives is *"keys do not leave"*, not *"you pasted
  badly"*.
- **R3 -- `mode` still decides money, unchanged.** `paper=False` construction still requires
  `WEAVER_ALLOW_LIVE=1` (`alpaca_adapter.py:143-170`), and `scripts/devkit` still has no live path at all. R2's
  class check means a `paper` profile cannot name the live host, so an endpoint cannot turn a simulated run into
  a real-money one, and it cannot bypass the choke point either: the guard is on the flag, which is what the
  comment at `:143` already says.
- **R4 -- no credential crosses an origin.** Every request that carries `APCA-API-KEY-ID` /
  `APCA-API-SECRET-KEY` is https, is aimed at the resolved host, and **does not follow redirects**. Measured,
  because "we don't redirect" is not the risk -- the venue's server answering with a 30x is:
  `alpaca-py` already sets `"allow_redirects": False` (`alpaca/common/rest.py:112-118`, with a comment about a
  non-SSL endpoint being redirected http->https); `httpx` defaults to `follow_redirects=False`, which this plan
  wants stated explicitly at the call site (`alpaca_adapter.py:469`) and pinned by a test rather than inherited
  from a library default; and **`urllib.request` may never carry the pair** -- its default opener installs
  `HTTPRedirectHandler` and its `redirect_request` drops only `Authorization` and `Content-Length` on a
  redirect, so an `APCA-*` header would be re-sent to whatever host the 30x named. There is a live instance of
  exactly that bug: `scripts/devkit/paper_press.py:188-199` (an untracked local runner, not in any branch)
  sends both values through `urllib.request.urlopen`. It is not a plan problem, it is a defect this plan
  requires fixed -- httpx with redirects off -- before that file may be committed at all.

**Explicitly out of scope, so this stays a small change:** the historical **data** host (`data.alpaca.markets`)
stays a constant -- one knob per decision, and the profile field is documented as the *trading* host. No loopback
or proxy host is allowed by R2; a local stand-in venue is a separate decision with its own credential story, and
reopening it here is what the deleted fake-venue stack was.

## 3. Where the check lives, and why twice

`src/` is authoritative: one pure function, `resolve_trading_base_url(mode: bool, claimed: str | None) -> str`,
next to the constants it defaults to. `None` returns today's constant, so every existing call site keeps working
untouched. `scripts/devkit/credentials.py` keeps its own small table and comparison, because that module is
deliberately importable with no service dependencies; the two tables are pinned against each other by
`tests/unit/test_devkit_credentials.py::test_the_two_host_constants_agree_with_the_adapter`, which is what stops
the mirror from drifting. The loader's job stays *checking a claim the human wrote*; the adapter's job is
*dialing*, and after this change the adapter honours what it was given.

## 4. Code changes, in the order they should land

1. `src/veda/adapters/alpaca_adapter.py` -- `resolve_trading_base_url()` + `__init__(..., base_url: str | None =
   None)`; `:458-459` uses the resolved value; `connect()` passes it as `url_override=` to `TradingClient`
   (`alpaca/trading/client.py:74-84`: `url_override` replaces only the base, and `rest.py:108-110` builds
   `base_url + "/" + version + path`, which is why R1 strips the suffix -- an override of `.../markets/v2` really
   would produce `/v2/v2/account`); `follow_redirects=False` stated at `:469`; the stale comment at `:143` ("the
   config `base_url` is read by nothing") is corrected in the same edit.
2. `src/veda/adapters/factory.py:31-36` -- pass `credentials.base_url` through. This is the line F-8 names.
3. `src/config.py` -- docstring only: the two fields say what consumes them now.
4. `scripts/devkit/credentials.py` -- normalise per R1 (including `/v2`), apply R2's host set instead of the
   exact-string comparison, keep refusing `http://` and unknown hosts.
5. `scripts/ci/venue_snapshot.py:33-37` -- a second trading client, built from `ALPACA_PAPER_API_KEY`/`SECRET` in
   the environment with no base url at all, deliberately independent of the product ("the rig reads for itself").
   It resolves through the same function rather than keeping a private default, because R4's rule is that the
   pair only ever travels to a resolved, class-checked host; its independence is about *what it asks the venue*,
   which stays duplicated on purpose, not about *where it sends its credentials*.
6. `scripts/ci/paper_soak.py` -- the venue note prints what the run actually dials, which after this change is
   the resolved value rather than only a constant.
7. Any devkit identity request (`read_account_back` and its successors) uses the same resolution and a
   no-redirect client -- see R4.

**The data host is left alone on purpose, and a test asserts it stayed alone** -- the review round accepted the
asymmetry: under R2 each money class has exactly one legal trading origin, so an operator cannot move where
market data comes from. The hard-coded data requests at `scripts/ci/resting_order.py:156` and
`.github/workflows/alpaca-integration.yml:258`, and the paper-identity probe at
`.github/workflows/paper-soak.yml:138`, stay as they are.

**One consequence nobody has asked for**: `.github/workflows/paper-soak.yml:95` and
`alpaca-integration.yml:160` already export `ALPACA_PAPER_BASE_URL=https://paper-api.alpaca.markets`. Today that
value is read into a struct and dropped; after this change it aims the lane. The value is unchanged, so the lane
goes nowhere new -- but a workflow file becomes load-bearing for where credentials are sent, and that is a line
the reviewer should read rather than discover.

## 5. Tests, written and watched red before step 4 of any code

| # | Test | What it proves |
| --- | --- | --- |
| T1 | adapter given `.../markets/v2` requests exactly `<host>/v2/account/activities` | R1 normalisation: his paste works, and does not double |
| T2 | adapter given `https://evil.example.com` refuses **before** any client exists, no request sent | R2: keys cannot be aimed at an unknown host |
| T3 | adapter `paper=True` given `api.alpaca.markets` refuses | R2's money-class check: an endpoint cannot upgrade a run to real money |
| T4 | `create_alpaca_adapter(credentials)` carries `credentials.base_url` into the adapter | **F-8 closed**: the field has a consumer |
| T5 | `paper=False` without `WEAVER_ALLOW_LIVE` still refuses, with and without a `base_url` | R3: the choke point is untouched by this change |
| T6 | the constructed historical data client still dials the constant data host | scope did not creep |
| T7 | devkit loader accepts `.../v2`, accepts either host of the right class, refuses `http://` and an unknown host | the mirror behaves, and the owner's paste is honoured at the file layer too |
| T8 | a 30x from the venue's own host does not carry the pair onward: the activities client is built with redirects off, and no credentialed request uses `urllib.request` | R4: the leak is the venue's server pointing us somewhere else, not us mistyping it |
| T9 | `venue_snapshot.py`'s trading client dials the resolved host like every other consumer | §4.5: the rig stays independent in what it asks, not in where its credentials go |

## 6. Verification, cost, and the thing that blocks landing

Unit tests and the free lanes (`backend-ci`, `frontend-ci`, `compose-smoke`, `e2e`) prove the logic. **Steps 1-3
touch `src/veda/**`, so the Alpaca integration lane fires** -- and it currently hard-fails on missing credentials,
because the owner deleted `ALPACA_TEST_API_KEY` / `ALPACA_TEST_API_SECRET` and CRED-2 forbids falling back to
another pair. That failure costs nothing and places nothing: it dies before it holds a pair. It does mean **this
change cannot be merged until those two secrets exist again**, and I am stating that as a dependency on the box,
not asking him for a key. Nothing in this plan places an order, cancels one, or touches a position.

Rollback is a revert: with the field ignored again, the constants decide, and the value in the credential file
stays legal either way -- so an implementation that turns out wrong is not a stuck system.

## 7. Register and document edits that must land in the same change

`docs/RELIABILITY_PLAN.md` §0 -- **F-8 annotated closed** with the implementing commit (the entry stays readable;
closing is not deleting). `docs/CREDENTIALS_AND_ACCOUNTS.md` CRED-7 -- the `endpoint` row changes from "checked,
never used" to "used, after normalisation, within the venue's own hosts for its money class", credited as usual.
`docs/devkit.md` -- the `/v2` paragraph is replaced by R1/R2: the suffix is now stripped, not refused.
`docs/architecture/config.md` -- if it documents `ALPACA_*_BASE_URL`, it gains the consumer.

## 8. How the three open decisions were settled, and by whom

1. **R2's shape -- hard-coded venue hosts, and do not unify them with `VENUE_HOSTS`.** Asked of the review round,
   answered by it: `scripts/ci/paper_soak.py:67` already keeps a list named like this one, and the reviewer read
   what uses it (`paper_soak.py:581-608`) -- it is a **fault-injection target set**, the domains the rig points at
   loopback to prove what fails when the venue is unreachable. A list of things to break and a list of things the
   credentials may be sent to are different permissions wearing similar names, and merging them would let a
   fault-injection edit silently widen where the pair travels. Two lists, separate files, separate purposes; a
   config-driven allow-list is rejected because nothing would read it -- that is F-8 one level up.
2. **The loader normalises too** (author's choice, stated rather than done silently). The loader is where the human
   is standing when the value is wrong, so it should say "I will use `https://…markets` for this" instead of
   refusing a value `src/` would have accepted. Both sides normalise identically; the pin test in §3 is what stops
   the two from disagreeing later.
3. **The money-class mismatch is enforced in the adapter, not only in the loader** (author's choice). The loader
   checks a claim a human wrote; the adapter is where a hand-built `AlpacaCredentials` -- a test fixture, a future
   call site, an env-var-only path like `venue_snapshot.py` -- becomes a socket. One check there covers all three,
   and it sits beside the live guard that already refuses on the same flag.

Still open, and it is the reviewer's to reopen: whether `venue_snapshot.py` should resolve through the shared
function (this plan's §4.5) or be granted an explicit exception as a deliberately independent rig. The reviewer
asked for §4 to cover it; the plan takes that as "resolve it the same way", and a counter-reading is welcome.
