# Local devkit — what is in this folder now

Two things live in `scripts/devkit/`: a credential loader (`credentials.py`, template
`credentials.example.json`) and a thin venv wrapper (`with-venv.sh`). That is all, and the reduction is
the point.

**What was deleted, and why it was not fixed.** This folder used to carry a fake-venue stack — `up.sh`,
`down.sh`, `lib.sh`, `soak.sh`, `replay_tape.py` — that brought up a service against a loopback stand-in
with dummy keys. It could not work and its own document admitted it: `ALPACA_PAPER_BASE_URL` was
decorative. Corrected 2026-12-19, because the sentence this paragraph carried was too strong — the variable
**is** read, by `src/config.py:94`, into `AlpacaCredentials.base_url`; what is true is that **nothing dials
with it**: `src/veda/adapters/factory.py:32-36` drops the field before the adapter is built, and the host
comes from a class constant in `src/veda/adapters/alpaca_adapter.py` selected by a `paper=` flag
(`:458`). Read into a struct nobody uses is still decorative — F-8's finding — and the consequence was
unchanged: the stack that "pointed at a fake" would have reached the **real** host while holding dummy
keys. Fixing it needed the `base_url` seam in `src/`, which was reviewed and never landed (F-8); guarding
it would have added a check for a thing that should simply not exist. Deleted, no replacement, no new
guard.

A local run against the real paper account is the next increment. It has to load its credential through
`credentials.py` — not by exporting `ALPACA_*` — and its artifact has to carry the account read-back
(`account_id`), because a label proves intent and nothing else (CRED-6).

## The one credential file

`credentials.py` reads exactly one file, mode 600, outside every git working tree. On this box that file
is `/d/Projects/lattice/anchor/.weaver/credentials.json` (Windows
`D:\Projects\lattice\anchor\.weaver\credentials.json`); any other box sets `WEAVER_DEVKIT_CREDENTIALS`.
`docs/CREDENTIALS_AND_ACCOUNTS.md` owns why this file and not the older two.

Each profile declares two things, and they are different questions. **`venue`** is which exchange the
account lives on -- only `alpaca` is implemented, and an unknown value is refused, because speaking to
Alpaca as if it were somewhere else is a wrong conversation with someone's money. **`mode`** is whether
the money is real -- `paper` or `live`; the word is CRED-6's own ("our own requested mode, labelled as
ours"), not a new coinage.

| slot | `venue` | `mode` | `devkit_may_trade` | what it is |
| --- | --- | --- | --- | --- |
| `lane` | `alpaca` | `paper` | `true` | the disposable account. CI runs here, and so does any forward evidence run (D-25) |
| `soak` | `alpaca` | `paper` | absent | the account he reads results from. Never an automation target (CRED-1) |
| `live` | `alpaca` | `live` | absent | real money, stored here by his ruling. This tool has no path that spends it |

**An `endpoint` field is allowed per profile, and it is not allowed to be inert.** The owner asked for the
venue's host to be visible in the file (2026-12-19), and he is right that a file whose job is to say which
account a run means should not hide where it points. What stays refused is the decorative version — the
shape F-8 documents for the config layer, where a base URL is read into a struct nothing uses. So the field
is compared against the host its own `mode` dials (`MODE_BASE_URL`, pinned by a test to
`AlpacaAdapter.PAPER_TRADING_URL` / `LIVE_TRADING_URL`): a profile whose `endpoint` disagrees with its
`mode`, or names a plain-`http://` host, is refused before any value is read. Filling it wrong therefore
stops a run out loud instead of quietly aiming one somewhere nobody chose — which is the only way a second
copy of a hostname earns its place. Leaving it out is legal, and `describe()` prints the host actually in
 use; a real run's artifact carries the `account_id` the venue read back. The field is used -- but it cannot
 retarget a run's money: `mode` decides the class, and what blocks money is `WEAVER_ALLOW_LIVE`, named in
 `docs/CREDENTIALS_AND_ACCOUNTS.md` CRED-7, which nothing in this repository sets.

**The endpoint is honoured, and a `/v2` suffix is stripped rather than refused.** This paragraph described the
first version, which compared the value against a bare constant and refused the host written with a suffix -- the
spelling the venue's own examples teach (`/v2/account`). That was corrected the same day, on the owner's argument
that a tool refusing his correctly-intended paste has the bug, not he (`docs/ENDPOINT_OVERRIDE_PLAN.md` R1-R2).
`resolve_trading_base_url` (`src/veda/adapters/alpaca_adapter.py`) now trims whitespace, a trailing `/` and a
trailing `/v2`, because both consumers add their own version segment -- the activities read builds
`f"{base_url}/v2/account/activities"`, and `alpaca-py` builds `TradingClient` with `api_version="v2"` and hands it
`url_override`. Writing the bare host and writing it with the suffix reach the same place.

**What is still refused is the destination, not the spelling.** Not https, a port, userinfo, a path, or any host
other than the venue's own trading host *for the class `mode` declares* -- `paper` cannot name
`https://api.alpaca.markets`, which is what keeps this field from turning a simulated run into a real-money one.
The reason the host is checked at all is that every request carries `api_key` and `api_secret` as headers, so the
accepted host is the host the pair is sent to. A refusal never prints the value it refused: a URL is where people
put credentials, and the loader's messages name origins only.

**Migrating this file never stages through a second file.** Read, build in memory, write a temporary file in
the same directory, `os.replace` -- which is what `--enter` does. That temporary file is part of the atomic
write; a separate copy kept "to convert" is a second credential file under another name, and nothing checks
it: no placement rule, no permission check, no refusal of a committable path. The loader neither checks nor
tracks such a copy, so nothing about it says whether it is current or whether deleting it is safe.

**The `devkit_may_trade` mark is CRED-1 as a mechanic, not as prose.** Before it existed, "soak is never
an automation target" lived in a description string the code printed and never read, so
`--profile soak`, `WEAVER_DEVKIT_PROFILE=soak`, or one mistyped `default:` line sent a run at the account
the ruling protects. Now the absence of the mark refuses selection **before any value is read**, and the
refusal names the ruling it carries. Save a pair into `soak` whenever you like — saving and selecting are
different acts.

The loader also: never takes a value from the environment (a parent shell's `ALPACA_*` cannot override the
file); checks a declared `endpoint` against the constant its `mode` dials and refuses a disagreement —
naming the expected host and never the value in the file, because a URL is a place people put credentials
and a refusal must not become the place a pasted secret is printed; refuses a file that is group- or
world-readable, a profile that omits its `venue`, an empty value, and a file inside a path git would
commit; prints only lengths and labels, never values; and does not echo the offending line when the JSON is
malformed. `--enter` runs the `venue`, `mode` and `endpoint` checks on an existing profile **before** the
first hidden prompt, so a profile that could never be loaded never costs a paste. Saving and selecting stay
different acts: `--enter soak` is allowed and still refuses to load, because CRED-1's mark is about trading,
not about who may type a value into a slot.

## Commands

```sh
python scripts/devkit/credentials.py --check              # which slot the file's default selects
python scripts/devkit/credentials.py --check --profile lane
python scripts/devkit/credentials.py --enter soak         # hidden paste, saves, does not select
```

The last line of a successful check is a reminder, not evidence: the slot name says which account we
*intended*. The venue's `account_id` read-back is the evidence of which account we reached.

## Boundaries

- Nothing in `scripts/devkit/` is imported by `src/`.
- A devkit run is **not** release evidence and is not wired into any CI lane. It is for working.
- No profile-name synchronizer, generator, or drift test exists here on purpose. Identity is
  `account_id` read back from the venue; a name is a convenience that can lie.
