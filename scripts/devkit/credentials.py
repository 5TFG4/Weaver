"""Read this box's venue credentials. This module is the only reader of the file.

Owner ruling, 2026-12-18: the owner edits one file by hand and types nothing else, and asked for an
explicit format instead of a shell env file. JSON, because the standard library parses it -- no parser
dependency, and nothing is sourced by a shell, which is how a value ends up in a `bash -x` log.

The contract, from the reviewer ruling of 2026-12-18:

  * values come from this file only. An ``ALPACA_*`` value sitting in the caller's environment is never
    consulted, so a stale export cannot impersonate a configured account;
  * a missing or blank value fails. There is no fallback to another profile, and none to an account the
    owner reads results from (CRED-1, CRED-2);
  * a file readable by group or other is refused. This permission rule is our own local choice, not a
    domain standard, and a rule nobody checks is decoration;
  * nothing here prints a value, in success or in failure -- only the profile label and byte lengths,
    the same kind of line CI already prints (``.github/workflows/paper-soak.yml:131``);
  * **there is no live path in this module.** ``PAPER_BASE_URL`` is a constant, the devkit has no
    switch to release, and a run that authenticates there has proven it reached the simulated
    environment. It has proven nothing about the key's nature -- CRED-6 records that the venue cannot
    answer that question -- so the profile label is intent and the venue's account read-back is the
    evidence.

    Scoped honestly, because the sentence above is about this module only: the product does have a
    real-money path -- ``src/veda/adapters/alpaca_adapter.py`` carries a live URL constant chosen by a
    ``paper=`` flag and selected by deployment configuration -- and nothing this box starts reaches it.
    Storing a real-money pair in the credential file is the owner's arrangement (2026-12-19); trading it
    is not a capability anything under ``scripts/devkit`` has.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PAPER_BASE_URL = "https://paper-api.alpaca.markets"

#: Owner placement ruling, 2026-12-18: the file lives on the disk bound to his machine, not inside the
#: agent sandbox, so a sandbox rebuild does not cost him his keys and he can open it in an editor. The
#: path is odd on purpose -- ``/d/Projects/lattice/anchor/.weaver/`` is the one folder that holds every
#: credential on this box, the same directory the owner's own files (D-9) sit in, on the one host-backed
#: share mounted here, so a container rebuild spares it. From Windows the same file reads
#: ``D:\\Projects\\lattice\\anchor\\.weaver\\credentials.json``. It is the only credential file this
#: box reads: the two files D-9 named and the checker that parsed them are archived under
#: ``.weaver/legacy-20261219/``, because one paste job needs one shape. Any other box points at its own
#: file with ``WEAVER_DEVKIT_CREDENTIALS`` rather than editing this constant.
MACHINE_DEFAULT_PATH = "/d/Projects/lattice/anchor/.weaver/credentials.json"

#: The only account type this tool will touch. The type is a field in the file, not a hint in a name:
#: this repository already has a case where a variable named ``ALPACA_PAPER_*`` carried the disposable
#: account's pair (``.github/workflows/paper-soak.yml:93-94`` injects ``ALPACA_TEST_*`` under those
#: names), so a name -- profile, variable, or dashboard nickname -- proves nothing about money.
PAPER_VENUE = "paper"

PATH_ENV_VAR = "WEAVER_DEVKIT_CREDENTIALS"
PROFILE_ENV_VAR = "WEAVER_DEVKIT_PROFILE"

#: The two names every downstream reader already uses (``scripts/ci/venue_snapshot.py``,
#: ``src/config.py``). Created by :func:`apply_to_environ`, never read from the caller.
ENV_KEY = "ALPACA_PAPER_API_KEY"
ENV_SECRET = "ALPACA_PAPER_API_SECRET"


class CredentialError(Exception):
    """A reason to refuse to run. Message text is safe to print: it never holds a value."""


@dataclass(frozen=True)
class Profile:
    label: str
    description: str
    venue: str
    api_key: str
    api_secret: str
    base_url: str
    source: Path

    def describe(self) -> str:
        """The only line about a profile that is safe to print. No value, not even a fragment.

        The ``what`` label leads the line: a run has to say which account it means before it says
        anything about size. It is a human's note, not evidence -- the venue's read-back ``account_id``
        is what proves which account answered (CRED-7).
        """
        return (
            f"profile {self.label} ({self.description}): api_key {len(self.api_key)} bytes, "
            f"api_secret {len(self.api_secret)} bytes, venue {self.venue}, endpoint {self.base_url}"
        )


def resolve_path(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    from_env = os.environ.get(PATH_ENV_VAR)
    return Path(from_env if from_env else MACHINE_DEFAULT_PATH)


def resolve_profile_name(
    available: list[str], explicit: str | None = None, file_default: str | None = None
) -> str:
    if explicit:
        return explicit
    from_env = os.environ.get(PROFILE_ENV_VAR)
    if from_env:
        return from_env
    if file_default:
        # The file's own `default`. It is consulted after an explicit choice so that a run still says
        # which account it intended; whatever wins, the run prints it and the venue read-back proves it.
        return file_default
    if len(available) == 1:
        # One account configured: naming it is the caller's job, not a decision made here.
        return available[0]
    raise CredentialError(
        f"no profile selected and there is more than one ({', '.join(available)}); "
        f"pass --profile or set {PROFILE_ENV_VAR}"
    )


def _read_json(source: Path) -> dict:
    try:
        raw = json.loads(source.read_text())
    except json.JSONDecodeError as exc:
        # Location only. Echoing the offending line can echo a value.
        raise CredentialError(
            f"{source} is not valid JSON (line {exc.lineno} column {exc.colno})"
        ) from exc

    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("profiles"), dict)
        or not raw["profiles"]
    ):
        raise CredentialError(
            f"{source} needs a top-level 'profiles' object with at least one profile"
        )
    return raw


def _assert_not_committable(source: Path) -> None:
    """Refuse a credential file that git could commit.

    The whole placement rule is "we never commit the value", so it is enforced here rather than left to
    whoever picked the directory. Inside a working tree is fine only when git itself says the exact path
    is ignored -- a blanket "never inside a repo" would ban the obvious places without being safer.
    """
    probe = source.parent if source.parent.exists() else source
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=probe,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        # No git on this box: nothing here can commit it today. Say so rather than stay silent.
        print("  note: git not found, so the credential file's ignore status was not checked")
        return
    if top.returncode != 0:
        return
    if subprocess.run(["git", "check-ignore", "-q", str(source)], cwd=probe).returncode != 0:
        raise CredentialError(
            f"{source} sits inside the git working tree {top.stdout.strip()} and .gitignore does not "
            f"cover it -- move it out, or add an ignore rule for that exact path"
        )


def _require_paper_venue(name: str, entry: dict, source: Path) -> str:
    """Return the declared venue, refusing anything that could spend money.

    Refusing here is cheap and exact: the loader has no live path at all, so a profile declaring
    ``live`` is not something this tool mis-handles later -- it is a profile it must not select. The
    owner's ruling 2026-12-19 stores a real-money pair in this same file so no later session asks him
    for it again, and that is fine: storage is not a path. The guard lives here, not in the file's
    permission bits -- no code of ours places an order with a ``live`` profile, and a live order stays
    his own instruction at the time.
    """
    venue = str(entry.get("venue") or "").strip().lower()
    if not venue:
        raise CredentialError(
            f'profile {name!r} in {source} has no "venue" field: write venue: "paper" for a simulated '
            f'money-free account, or venue: "live" for one that can spend money'
        )
    if venue != PAPER_VENUE:
        raise CredentialError(
            f"profile {name!r} declares venue {venue!r} and this tool has no path for it. Storing it here "
            f"is the owner's arrangement; using it is not this tool's. Nothing in scripts/devkit places an "
            f"order that spends money, and none will be added without his instruction at the time."
        )
    return venue


def load(profile: str | None = None, path: str | os.PathLike[str] | None = None) -> Profile:
    source = resolve_path(path)

    if not source.exists():
        raise CredentialError(
            f"no credential file at {source}. Copy scripts/devkit/credentials.example.json there, "
            f"fill one profile in, and chmod 600 it. Nothing here will create or fetch it."
        )

    _assert_not_committable(source)
    mode = stat.S_IMODE(source.stat().st_mode)
    if mode & 0o077:
        raise CredentialError(
            f"{source} is readable beyond its owner (mode {mode:o}); chmod 600 it before running"
        )

    raw = _read_json(source)
    profiles = raw["profiles"]
    file_default = raw.get("default")
    name = resolve_profile_name(
        sorted(profiles), profile, str(file_default) if file_default else None
    )
    if name not in profiles:
        raise CredentialError(
            f"profile {name!r} is not in {source}; configured: {', '.join(sorted(profiles))}"
        )

    entry = profiles[name]
    if not isinstance(entry, dict):
        raise CredentialError(f"profile {name!r} in {source} must be an object")

    venue = _require_paper_venue(name, entry, source)

    # CRED-1 as a mechanic, not as prose: "the soak account is never an automation target" lived in the
    # ``what`` string, which this module prints and never reads, so ``--profile soak``,
    # ``WEAVER_DEVKIT_PROFILE=soak`` or a one-line ``default: soak`` could send a run at the account the
    # ruling protects. Only a slot he marked writable may reach a trading path, and the absence of the
    # mark is the refusal -- a value has to be typed by a human who meant it.
    if entry.get("devkit_may_trade") is not True:
        raise CredentialError(
            f'profile {name!r} in {source} is not marked "devkit_may_trade": true, so nothing here may '
            f"trade it. That mark is CRED-1's mechanical carrier: destructive automation runs on the "
            f"disposable account only, and the soak account is never an automation target. Write the mark "
            f"into a profile only when the owner rules that this slot may place orders."
        )

    blank = [
        field for field in ("api_key", "api_secret") if not str(entry.get(field) or "").strip()
    ]
    if blank:
        raise CredentialError(
            f"profile {name!r} has no {', '.join(blank)} in {source} -- fill it in"
        )

    return Profile(
        label=name,
        description=str(entry.get("what") or ""),
        venue=venue,
        api_key=str(entry["api_key"]),
        api_secret=str(entry["api_secret"]),
        base_url=PAPER_BASE_URL,
        source=source,
    )


def apply_to_environ(profile: Profile) -> Profile:
    """Hand the values to the in-process readers that already look them up by name.

    Deliberately in-process: exporting them through a shell would put them in a command line a
    tracing parent could print.
    """
    os.environ[ENV_KEY] = profile.api_key
    os.environ[ENV_SECRET] = profile.api_secret
    return profile


def enter(profile_name: str, path: str | os.PathLike[str] | None = None) -> Profile:
    """Read one profile's two values from the terminal and save them. Hidden input, no echo.

    The owner asked to type nothing except the values, and this box has no editor installed at all. This
    is the only function here that writes, and it writes only into the credential file: a value never
    reaches stdout, a log, a shell history line, or the agent's own context.
    """
    if not sys.stdin.isatty():
        raise CredentialError(
            "--enter has to run in a terminal; on a non-terminal stdin the paste would be echoed"
        )

    source = resolve_path(path)
    # Before any write: a first-time file in a working tree that git would happily commit has to be
    # refused on the way in, not after the value is already sitting there.
    _assert_not_committable(source)
    data = _read_json(source) if source.exists() else {"default": profile_name, "profiles": {}}
    profiles = data.setdefault("profiles", {})
    entry = dict(profiles.get(profile_name) or {})
    if entry:
        # An entry that already exists has to say what kind of account it is before we type anything
        # into it. A new one is created as paper for the simple reason that this tool has no other path.
        _require_paper_venue(profile_name, entry, source)

    key = getpass.getpass(f"api_key for profile '{profile_name}' (hidden): ").strip()
    secret = getpass.getpass(f"api_secret for profile '{profile_name}' (hidden): ").strip()
    if not key or not secret:
        # A slip of the Enter key must not blank a pair that already works.
        raise CredentialError(
            f"nothing pasted for {profile_name!r}; the file is left exactly as it was"
        )

    entry.update(
        {
            "what": entry.get("what") or profile_name,
            "venue": entry.get("venue") or PAPER_VENUE,
            "api_key": key,
            "api_secret": secret,
        }
    )
    profiles[profile_name] = entry
    # Written to a temporary file at mode 600 and then replaced atomically. Two reasons, both about the
    # one copy: opening the file itself for writing truncates it before anything can fail, and this file
    # sits outside git by the placement rule, so a write that dies halfway is not recoverable -- every key
    # in it would be gone and only the owner could re-paste them. os.open with the mode creates it private
    # from the first inode, so no value ever sits in a file the group can read. Same shape the CI driver
    # already uses for its evidence file.
    temporary = source.with_name(f"{source.name}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, source)
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise CredentialError(
            f"could not write {source}: {type(exc).__name__}. The file it would have replaced is left "
            f"exactly as it was; nothing in it was lost."
        ) from exc

    # Deliberately not ``return load(...)``: load enforces the CRED-1 writability mark, and pasting a
    # pair into a protected account (soak, or a live slot he fills) is something he is allowed to do.
    # Saving a value and selecting it to trade with are different acts.
    print(f"  saved into {source} (mode 600); other profiles in the file are untouched")
    venue = str(entry.get("venue") or "").strip().lower() or "paper"
    print(
        f"  profile {profile_name!r} venue {venue}; a new profile is created as paper -- edit the"
    )
    print("  venue field yourself if this account is something else")
    if entry.get("devkit_may_trade") is not True:
        print(
            f'  note: {profile_name!r} is not marked "devkit_may_trade": true, so nothing here can '
            f"trade it (CRED-1)"
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or load a devkit credential profile.")
    parser.add_argument(
        "--profile", default=None, help="which configured account to check (default: only one)"
    )
    parser.add_argument("--file", default=None, help=f"credential file (default: ${PATH_ENV_VAR})")
    parser.add_argument(
        "--enter",
        metavar="PROFILE",
        default=None,
        help="paste PROFILE's key and secret (input hidden) and save them into the file",
    )
    # Plain invocation is already the check, but this is the word the runbook and the owner use, and a
    # flag that quietly does nothing is cheaper than a runbook that names a flag which does not exist.
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    try:
        if args.enter:
            enter(args.enter, args.file)
            return 0
        profile = load(args.profile, args.file)
    except CredentialError as exc:
        print(f"refusing to run: {exc}", file=sys.stderr)
        return 1

    print(profile.describe())
    if profile.description:
        print(f"  what it is for: {profile.description}")
    print(
        "  note: this line says which account we intended; the venue's account read-back is the evidence"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
