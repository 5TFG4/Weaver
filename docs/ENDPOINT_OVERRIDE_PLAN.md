# Making the venue endpoint real: the plan, the rules, and what it costs

Status: **proposal, awaiting review.** No code in this repository is changed by this document. The first commit
that implements it must be reviewed against these rules, not against the prose here alone: the rules are the
deliverable, and line anchors are measurements taken at `fd20b36`. Round 1 returned **DISAGREE** (credentials
crossing an origin; a trading client the change list missed); round 2 returned **DISAGREE** again, having caught
that my own R4 contradicted my own §4 -- two credentialed data reads were being kept on the very client R4 bans,
and it measured the redirect to settle a header question I had asserted from a docstring and got wrong. This
revision closes both, corrects what R4 says F-8 and a rollback actually do, and adds §4.8-10 plus T8/T10. §8
records who settled each decision.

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
- **R4 -- no secret travels beyond the origin it was validated for, and never onward on a redirect.** The origin
  is whichever one the call was cleared for: **the class-checked trading origin, or the fixed data origin** -- the
  rule must name both, or a rule written only for trading credentials would push a data read at a trading host.
  The rule covers **any** secret we send, not just the venue pair: `scripts/ci/resting_order.py:84-91` carries our
  own `X-API-Key` service token to a `BASE_URL` nobody validated either, and the same fix applies. Three facts,
  measured rather than recalled:
  - `alpaca-py` already refuses redirects (`alpaca/common/rest.py:112-118`, with a comment about a non-SSL
    endpoint being redirected http->https) -- so SDK paths are covered today;
  - `httpx` defaults to `follow_redirects=False`, which is inherited rather than stated at
    `alpaca_adapter.py:469`; this plan wants it written there and pinned by a test, because an inherited default
    is a behaviour a later edit can flip without touching the call site;
  - **`urllib.request` follows redirects and carries every header with them.** Measured on this box against two
    local servers where the first answers 302 to the second: the target received `apca-api-key-id`,
    `apca-api-secret-key`, **and** `authorization` -- on both interpreters, Python 3.13.11 and 3.14.4. An earlier
    revision of this document claimed `redirect_request` sheds `Authorization` and `Content-Length`; that was
    read off a docstring, it is false, and the measurement above is what replaces it.
  So `urllib.request` may carry no secret at all. The redirect risk was never us mistyping a host -- it is the
  host we dialled deliberately replying with a 30x, which is why "the host was checked once, before the request"
  does not survive a redirect and R4 says *never onward*.

**Explicitly out of scope, so this stays a small change:** the historical **data** host (`data.alpaca.markets`)
stays a constant -- one knob per decision, and the profile field is documented as the *trading* host. Its
*destination* is out of scope; its **call sites are in scope for R4**, because a fixed destination is not a pass on
redirects, and two of them send the pair through `urllib.request` today (§4.8). No loopback or proxy host is
allowed by R2; a local stand-in venue is a separate decision with its own credential story, and reopening it here
is what the deleted fake-venue stack was.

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
8. `scripts/ci/venue_http.py` -- **new, and the reason R4 can be enforced instead of hoped for**: one helper that
   builds an opener whose redirect handler refuses any 30x, and refuses to send at all if the URL's origin is not
   the origin the caller was cleared for. Three call sites move onto it, and they are every place a secret leaves
   this repository through Python:
   - `scripts/ci/resting_order.py:84-91` -- our own `X-API-Key` service token to an unchecked `BASE_URL`;
   - `scripts/ci/resting_order.py:159-163` -- the venue pair to the fixed data host;
   - `scripts/devkit/paper_press.py:188-199` -- the venue pair to the profile's trading host. That file is still
     untracked, which is the only reason this is a plan item and not a defect report; it cannot land as it stands.
9. `.github/workflows/alpaca-integration.yml:253-262` -- the inline `python3 - <<'PY'` quote read carries both
   credentials through `urllib.request.urlopen` (`:260-262`) and cannot be moved onto the helper while it lives in
   a heredoc that a test cannot import. **It is extracted into `scripts/ci/venue_quote.py`** and called by name,
   which also deletes the copy-paste between it and `resting_order.py`. The alternative -- a unit test that greps
   the YAML for `urlopen` -- is rejected: it asserts that a file contains a word, not that a request refuses a
   redirect, and the difference is exactly what R4 is about.
10. `.github/workflows/paper-soak.yml:136-138` -- checked, not moved: that probe is `curl` without `-L`, measured
    here against a local redirector -- the redirect target received **no request**, so the pair does not travel. But
    the same measurement says curl exits **0 with an empty body** on a 302, so if the venue ever did redirect, this
    paper-identity probe would quietly read nothing instead of failing. Both halves belong in the comment R4 asks
    for: no leak, and no silent nothing -- because "safe because of a tool's default" reads identical to "unsafe" a
    year from now, and a probe whose failure mode is silence is how an observation stops being one.

**The data host's destination is left alone on purpose, and a test asserts it stayed alone** -- the review round
accepted the asymmetry: under R2 each money class has exactly one legal trading origin, so an operator cannot move
where market data comes from. What changed between revisions is that "left alone" no longer means its credentialed
requests keep a client that follows redirects.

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
| T4 | `create_alpaca_adapter(credentials)` carries `credentials.base_url` into the adapter | **F-8's base-url clause closed**: the field has a consumer |
| T5 | `paper=False` without `WEAVER_ALLOW_LIVE` still refuses, with and without a `base_url` | R3: the choke point is untouched by this change |
| T6 | the constructed historical data client still dials the constant data host | scope did not creep |
| T7 | devkit loader accepts `.../v2`, accepts either host of the right class, refuses `http://` and an unknown host | the mirror behaves, and the owner's paste is honoured at the file layer too |
| T8 | the inventory holds: a test walks the credentialed / token-bearing call sites named in §4 and §4.8-9 and asserts each is on the helper or a client with redirects stated off, so a new `urllib.request.urlopen` carrying a secret reddens it | R4: the leak is the venue's server pointing us somewhere else, not us mistyping it |
| T9 | `venue_snapshot.py`'s trading client dials the resolved host like every other consumer | §4.5: the rig stays independent in what it asks, not in where its credentials go |
| T10 | against two local servers where the first answers 302 to the second, the helper sends nothing to the second and raises -- measured the same way the defect was found, so the test is the measurement | R4 is behaviour, not a comment: this is the test that would have caught the claim I had to retract |

## 6. Verification, cost, and the thing that blocks landing

Unit tests and the free lanes (`backend-ci`, `frontend-ci`, `compose-smoke`, `e2e`) prove the logic. **Steps 1-3
touch `src/veda/**`, so the Alpaca integration lane fires** -- and it currently hard-fails on missing credentials,
because the owner deleted `ALPACA_TEST_API_KEY` / `ALPACA_TEST_API_SECRET` and CRED-2 forbids falling back to
another pair. That failure costs nothing and places nothing: it dies before it holds a pair. It does mean **this
change cannot be merged until those two secrets exist again**, and I am stating that as a dependency on the box,
not asking him for a key. Nothing in this plan places an order, cancels one, or touches a position.

Rollback is a revert, but it is **not value-transparent and an earlier revision of this document said otherwise**.
Reverting restores the loader that was merged in #93, and that loader **refuses** a value carrying a `/v2` suffix --
so an operator file written under the new rules can become unreadable the moment the code is reverted. The honest
statement of rollback is therefore: revert the code **and** un-suffix the file, which is two steps, and anyone
planning one should be told both. What stays true is that no credential changes and no money moves in either
direction.

## 7. Register and document edits that must land in the same change

`docs/RELIABILITY_PLAN.md` §0 -- **F-8 annotated as having one clause closed, not as closed.** The row carries four
claims (read it at `origin/dev:docs/RELIABILITY_PLAN.md:77`): `RunMode.PAPER/LIVE` have zero branches, the trading
client is chosen solely by `paper=`, the config `base_url` is read by nothing, and live-only credentials select a
live adapter. **This change closes the third only.** The other three stay open and the annotation has to say which
ones, or the next session reads a closed row and stops looking -- which is how F-8's third clause got believed for
as long as it did. `docs/CREDENTIALS_AND_ACCOUNTS.md` CRED-7 -- the `endpoint` row changes from "checked,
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

The `venue_snapshot.py` question the second round left open was closed by that round: it shares the trading-origin
resolver and keeps its own query logic, with no exception -- §4.5 is what was meant.
