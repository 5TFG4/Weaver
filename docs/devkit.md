# Local devkit — what is in this folder now

Two things live in `scripts/devkit/`: a credential loader (`credentials.py`, template
`credentials.example.json`) and a thin venv wrapper (`with-venv.sh`). That is all, and the reduction is
the point.

**What was deleted, and why it was not fixed.** This folder used to carry a fake-venue stack — `up.sh`,
`down.sh`, `lib.sh`, `soak.sh`, `replay_tape.py` — that brought up a service against a loopback stand-in
with dummy keys. It could not work and its own document admitted it: `ALPACA_PAPER_BASE_URL` was
decorative, because **no code in this repository reads a base-url variable** — the endpoint comes from a
class constant in `src/veda/adapters/alpaca_adapter.py`, selected by a `paper=` flag. So the stack that
"pointed at a fake" would have reached the **real** host while holding dummy keys. Fixing it needed the
`base_url` seam in `src/`, which was reviewed and never landed (F-8); guarding it would have added a
check for a thing that should simply not exist. Deleted, no replacement, no new guard.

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

**There is no endpoint field, and no URL of any kind, in this file -- deliberately.** The owner asked for
one, and the answer is that a URL here would have no consumer: nothing in `scripts/devkit` dials anything,
so the field could only be transcribed wrong and then block a run nobody chose to stop. What you need to
see is printed instead: `describe()` prints the endpoint actually handed to the readers (a constant,
`PAPER_BASE_URL`), and a real run's artifact carries the `account_id` the venue read back. And the live
host is not something this file can reach: what blocks money is `WEAVER_ALLOW_LIVE`, named in
`docs/CREDENTIALS_AND_ACCOUNTS.md` CRED-7, which nothing in this repository sets.

**The `devkit_may_trade` mark is CRED-1 as a mechanic, not as prose.** Before it existed, "soak is never
an automation target" lived in a description string the code printed and never read, so
`--profile soak`, `WEAVER_DEVKIT_PROFILE=soak`, or one mistyped `default:` line sent a run at the account
the ruling protects. Now the absence of the mark refuses selection **before any value is read**, and the
refusal names the ruling it carries. Save a pair into `soak` whenever you like — saving and selecting are
different acts.

The loader also: never takes a value from the environment (a parent shell's `ALPACA_*` cannot override
the file); treats the paper endpoint as a constant; refuses a file that is group- or world-readable, a
profile that omits its `venue`, an empty value, and a file inside a path git would commit; prints only
lengths and labels, never values; and does not echo the offending line when the JSON is malformed.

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
