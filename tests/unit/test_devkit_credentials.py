"""The credential reader refuses in every way that could otherwise end in a wrong account.

Fake values only -- no real credential and no order is involved anywhere here. Reviewer ruling of
2026-12-18 set this bar: missing field, empty field, a stale value inherited from the parent
environment, a group-readable file, a log that must stay clean, and the absence of a live path. Each
one is a case below, and each case asserts on what the code actually holds rather than on a copy of it.
"""

from __future__ import annotations

import importlib.util
import json
import stat
import sys
import traceback
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "devkit" / "credentials.py"

FAKE_KEY = "PKFAKEKEYKEYKEYKEY"
FAKE_SECRET = "sfaKEsecRETsecRETsecRET"


def _load_module() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("devkit_credentials", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec: the module defines a dataclass, and dataclasses resolves string
    # annotations through sys.modules[cls.__module__], which is None for a module nothing imported.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


creds = _load_module()


def _write(
    tmp_path: Path, profiles: dict, *, mode: int = 0o600, default: str | None = None
) -> Path:
    body: dict = {"profiles": profiles}
    if default is not None:
        body["default"] = default
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps(body, indent=2))
    path.chmod(mode)
    return path


def _one_profile(**overrides) -> dict:
    entry = {
        "what": "fake account",
        "venue": "alpaca",
        "mode": "paper",
        "devkit_may_trade": True,
        "api_key": FAKE_KEY,
        "api_secret": FAKE_SECRET,
    }
    entry.update(overrides)
    return {"lane": entry}


def test_missing_file_names_the_file_and_the_template(tmp_path: Path) -> None:
    missing = tmp_path / "nothing.json"
    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", missing)
    message = str(excinfo.value)
    assert "nothing.json" in message
    assert "credentials.example.json" in message, "the refusal has to say how to create the file"


def test_group_readable_file_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, _one_profile(), mode=0o644)
    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)
    assert "644" in str(excinfo.value)
    assert "chmod 600" in str(excinfo.value)


def test_empty_value_is_refused_and_names_the_field(tmp_path: Path) -> None:
    path = _write(tmp_path, _one_profile(api_secret="   "))
    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)
    assert "api_secret" in str(excinfo.value)
    assert "lane" in str(excinfo.value)


def test_unknown_profile_lists_the_configured_ones(tmp_path: Path) -> None:
    path = _write(tmp_path, {"lane": _one_profile()["lane"], "soak": dict(_one_profile()["lane"])})
    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("trading", path)
    message = str(excinfo.value)
    assert "lane" in message and "soak" in message


def test_a_value_inherited_from_the_environment_is_never_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale export must not be able to impersonate a configured account."""
    monkeypatch.setenv(creds.ENV_KEY, "SENTINEL-FROM-PARENT-SHELL")
    monkeypatch.setenv(creds.ENV_SECRET, "SENTINEL-FROM-PARENT-SHELL")
    path = _write(tmp_path, _one_profile())

    profile = creds.load("lane", path)

    assert profile.api_key == FAKE_KEY
    assert profile.api_secret == FAKE_SECRET
    assert "SENTINEL" not in (profile.api_key + profile.api_secret)


def test_describe_reports_lengths_and_never_a_value(tmp_path: Path) -> None:
    path = _write(tmp_path, _one_profile())
    profile = creds.load("lane", path)

    line = profile.describe()

    assert FAKE_KEY not in line and FAKE_SECRET not in line
    assert f"{len(FAKE_KEY)} bytes" in line
    assert f"{len(FAKE_SECRET)} bytes" in line
    assert "lane" in line
    assert "venue alpaca mode paper" in line
    # CRED-7: the human's label leads, so a log says which account a run meant before it says anything
    # about size -- and the venue read-back, not this text, is what proves which one answered.
    assert line.startswith("profile lane (fake account)")


def test_malformed_json_does_not_echo_the_offending_line(tmp_path: Path) -> None:
    path = tmp_path / "credentials.json"
    path.write_text('{"profiles": {"lane": {"api_key": "' + FAKE_KEY + '"}')
    path.chmod(0o600)

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    assert FAKE_KEY not in str(excinfo.value)
    assert "not valid JSON" in str(excinfo.value)


def test_no_base_url_variable_moves_this_module_off_the_constant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is proven here is narrow on purpose: this module hands back one constant and consults no
    base-url variable, environment or profile field. The product's own host choice lives in
    ``alpaca_adapter`` and is settled by deployment config -- a different question, not this test's."""
    monkeypatch.setenv("ALPACA_BASE_URL", "https://api.alpaca.markets")
    monkeypatch.setenv("ALPACA_PAPER_BASE_URL", "https://api.alpaca.markets")
    entry = dict(_one_profile()["lane"], base_url="https://api.alpaca.markets")
    path = _write(tmp_path, {"lane": entry})

    profile = creds.load("lane", path)

    assert profile.base_url == creds.PAPER_BASE_URL == "https://paper-api.alpaca.markets"


def test_two_accounts_and_no_selection_refuses_then_the_named_one_loads(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "lane": _one_profile()["lane"],
            "other": dict(_one_profile()["lane"], api_key="LKFAKEKEYKEYKEYKEY"),
        },
    )

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load(None, path)
    assert "more than one" in str(excinfo.value)

    assert creds.load("lane", path).label == "lane"


def test_the_machine_path_refuses_a_profile_the_owner_never_marked_writable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CRED-1 in code: only a slot he marked writable may be used to trade.

    ``soak`` is the account he reads results from, and CRED-1 says it is never an automation target.
    Before this test, that rule lived only in a ``what`` string that the code prints and never reads,
    and ``mode: paper`` was the only gate -- so ``WEAVER_DEVKIT_PROFILE=soak``, ``--profile soak`` or a
    one-line ``default: soak`` sent a run at the account the rule protects. The refusal happens before
    any value is read, and it names the ruling it is carrying.
    """
    entry = dict(_one_profile()["lane"], devkit_may_trade=None)
    entry.pop("devkit_may_trade")
    path = _write(tmp_path, {"lane": _one_profile()["lane"], "soak": entry})

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("soak", path)
    message = str(excinfo.value)
    assert "devkit_may_trade" in message and "CRED-1" in message
    assert FAKE_SECRET not in message

    assert creds.main(["--check", "--profile", "soak", "--file", str(path)]) == 1
    assert "CRED-1" in capsys.readouterr().err


def test_the_environment_variable_hits_the_same_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The env selection path is proven, not assumed to share the gate.

    ``WEAVER_DEVKIT_PROFILE`` outranks the file's own ``default``, so it is the quietest way for a run to
    end up on the protected account: nothing in the file changed, and the parent shell did it.
    """
    entry = dict(_one_profile()["lane"])
    entry.pop("devkit_may_trade")
    path = _write(tmp_path, {"lane": _one_profile()["lane"], "soak": entry}, default="lane")
    monkeypatch.setenv(creds.PROFILE_ENV_VAR, "soak")

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load(None, path)
    assert "CRED-1" in str(excinfo.value)
    assert FAKE_SECRET not in str(excinfo.value)


def test_a_failed_write_leaves_the_previous_file_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """His one credential file is never truncated in place.

    The file is outside git by the placement rule, so a write that dies halfway is not a recoverable
    mistake: every key in it would be gone and only he could re-paste them. Writing a temporary file and
    replacing atomically is the shape the CI driver already uses; this test is the reason it stays that
    way. It fails on a write-then-truncate implementation, which is what this module did until it existed.
    """
    path = _write(tmp_path, {"lane": _one_profile()["lane"]})
    before = path.read_bytes()
    _hidden(monkeypatch, FAKE_KEY, "a-different-secret-entirely")

    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated failure halfway through the write")

    monkeypatch.setattr(creds.json, "dump", explode)

    with pytest.raises(creds.CredentialError):
        creds.enter("lane", path)

    assert path.read_bytes() == before, "a half-written credential file destroys the only copy"
    assert not list(path.parent.glob("*.tmp")), (
        "the temporary file is cleaned up, not left holding values"
    )


def test_the_files_own_default_selects_but_an_explicit_choice_still_wins(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "lane": _one_profile()["lane"],
            "other": dict(_one_profile()["lane"], api_key="LKFAKEKEYKEYKEYKEY"),
        },
        default="other",
    )

    assert creds.load(None, path).label == "other"
    assert creds.load("lane", path).label == "lane"


def test_check_mode_exits_nonzero_on_refusal_and_prints_nothing_secret(
    tmp_path: Path, capsys
) -> None:
    path = _write(tmp_path, _one_profile(api_key=""))
    assert creds.main(["--profile", "lane", "--file", str(path)]) == 1
    assert FAKE_SECRET not in capsys.readouterr().out

    path = _write(tmp_path, _one_profile())
    assert creds.main(["--profile", "lane", "--file", str(path)]) == 0
    out = capsys.readouterr().out
    assert FAKE_KEY not in out and FAKE_SECRET not in out
    assert "profile lane" in out


def test_apply_to_environ_feeds_the_readers_that_already_look_these_names_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    monkeypatch.delenv(creds.ENV_KEY, raising=False)
    monkeypatch.delenv(creds.ENV_SECRET, raising=False)
    path = _write(tmp_path, _one_profile())

    creds.apply_to_environ(creds.load("lane", path))

    assert os.environ[creds.ENV_KEY] == FAKE_KEY
    assert os.environ[creds.ENV_SECRET] == FAKE_SECRET


# -- the paste-in path: this box has no editor, so entering a profile has to be the input method --


def _hidden(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Answer the hidden prompts with canned values, and collect the prompt text so a test can read it."""
    monkeypatch.setattr(creds.sys.stdin, "isatty", lambda: True)
    queue = iter(answers)
    asked: list[str] = []

    def fake_getpass(prompt: str = "") -> str:
        asked.append(prompt)
        return next(queue)

    monkeypatch.setattr(creds.getpass, "getpass", fake_getpass)
    return asked


def test_enter_saves_without_printing_and_leaves_the_other_profile_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    path = _write(
        tmp_path,
        {
            "soak": _one_profile(api_key="", api_secret="")["lane"],
            "lane": dict(_one_profile()["lane"], api_key="LKOTHERKEYHERE"),
        },
        default="lane",
    )
    asked = _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)

    assert creds.enter("soak", path) is None, "saving a pair is not selecting it to trade (CRED-1)"

    written = json.loads(path.read_text())
    assert (written["profiles"]["soak"]["api_key"], written["profiles"]["soak"]["api_secret"]) == (
        FAKE_KEY,
        FAKE_SECRET,
    )
    printed = capsys.readouterr()
    assert (
        FAKE_KEY not in printed.out + printed.err and FAKE_SECRET not in printed.out + printed.err
    )
    saved = json.loads(path.read_text())
    assert saved["profiles"]["lane"]["api_key"] == "LKOTHERKEYHERE"
    assert saved["default"] == "lane", "entering one profile must not decide which one a run uses"
    assert FAKE_KEY not in "".join(asked) and FAKE_SECRET not in "".join(asked)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_an_empty_paste_leaves_a_working_pair_exactly_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _one_profile())
    before = path.read_bytes()
    _hidden(monkeypatch, "   ", "   ")

    with pytest.raises(creds.CredentialError):
        creds.enter("lane", path)

    assert path.read_bytes() == before


def test_enter_refuses_when_it_is_not_running_in_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _one_profile())
    monkeypatch.setattr(creds.sys.stdin, "isatty", lambda: False)

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.enter("lane", path)

    assert "terminal" in str(excinfo.value)
    assert json.loads(path.read_text())["profiles"]["lane"]["api_key"] == FAKE_KEY


def test_enter_creates_the_file_for_a_box_that_has_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "credentials.json"
    _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)

    assert creds.enter("soak", target) is None

    assert json.loads(target.read_text())["profiles"]["soak"]["api_secret"] == FAKE_SECRET
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    # A profile created here can only be paper: this tool has no live path to offer instead.
    saved = json.loads(target.read_text())["profiles"]["soak"]
    assert saved["venue"] == "alpaca", (
        "a new profile is created for the one venue this code speaks to"
    )
    assert saved["mode"] == "paper", "a new profile is never created as a mode that can spend money"


def test_an_unimplemented_venue_is_refused_because_it_is_a_lie(tmp_path: Path) -> None:
    """The exchange field is checked because a wrong one changes what the run believes.

    Nothing dials a second exchange, so a profile claiming `binance` would be spoken to as if it were
    Alpaca -- a silently wrong conversation with someone's account. Adding an exchange is a code change,
    and the refusal says so instead of pretending.
    """
    entry = dict(_one_profile()["lane"], venue="binance")
    path = _write(tmp_path, {"lane": entry})

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    message = str(excinfo.value)
    assert "binance" in message and "not implemented" in message
    assert FAKE_SECRET not in message


def test_an_unknown_mode_is_refused_and_names_the_two_it_knows(tmp_path: Path) -> None:
    """`mode` decides whether money is real, so a value outside the two is never a typo to guess at."""
    entry = dict(_one_profile()["lane"], mode="sandbox")
    path = _write(tmp_path, {"lane": entry})

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    message = str(excinfo.value)
    assert "sandbox" in message and "paper" in message and "live" in message
    assert FAKE_SECRET not in message


def test_a_profile_that_does_not_declare_its_account_type_is_refused(tmp_path: Path) -> None:
    entry = dict(_one_profile()["lane"])
    entry.pop("mode")
    path = _write(tmp_path, {"lane": entry})

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    assert "mode" in str(excinfo.value)


def test_a_live_profile_is_refused_without_editing_the_owner_about_storage(tmp_path: Path) -> None:
    entry = dict(_one_profile()["lane"])
    entry["mode"] = "live"
    path = _write(tmp_path, {"lane": entry})

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    message = str(excinfo.value)
    # What the refusal must claim: this tool has no spending path. Where the owner keeps a real-money pair
    # is his arrangement (ruled 2026-12-19), and an earlier wording of this message told him that storage
    # was wrong -- this assertion is what stops that sentence from coming back.
    assert "no path for it" in message
    assert "spends money" in message


def test_enter_refuses_a_live_profile_before_it_asks_for_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = dict(_one_profile()["lane"])
    entry["mode"] = "live"
    path = _write(tmp_path, {"lane": entry})
    asked = _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)
    before = path.read_bytes()

    with pytest.raises(creds.CredentialError):
        creds.enter("lane", path)

    assert asked == [], "refuse before the prompt, so no value is ever taken in for a live account"
    assert path.read_bytes() == before


# -- placement: the whole rule is "we never commit the value", so the code has to be able to refuse it --


class _Done:
    def __init__(self, returncode: int, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout


def _git(
    monkeypatch: pytest.MonkeyPatch, *, top: int, top_out: str = "", ignored: int = 0
) -> list[str]:
    seen: list[str] = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd[1])
        if cmd[1] == "rev-parse":
            return _Done(top, top_out)
        return _Done(ignored)

    monkeypatch.setattr(creds.subprocess, "run", fake_run)
    return seen


@pytest.fixture(autouse=True)
def _outside_any_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """Placement is "no working tree" unless a test below says otherwise.

    Without this, whether the suite passes would depend on where the test runner happened to put tmp_path.
    """
    _git(monkeypatch, top=1)


def test_a_credential_file_git_could_commit_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _one_profile())
    seen = _git(monkeypatch, top=0, top_out="/repo\n", ignored=1)

    with pytest.raises(creds.CredentialError) as excinfo:
        creds.load("lane", path)

    assert "/repo" in str(excinfo.value)
    assert ".gitignore" in str(excinfo.value)
    assert seen == ["rev-parse", "check-ignore"]


def test_a_path_git_declares_ignored_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _one_profile())
    _git(monkeypatch, top=0, top_out="/repo\n", ignored=0)

    assert creds.load("lane", path).label == "lane"


def test_outside_a_working_tree_there_is_nothing_to_ignore_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(tmp_path, _one_profile())
    seen = _git(monkeypatch, top=1)

    assert creds.load("lane", path).label == "lane"
    assert seen == ["rev-parse"]


def test_enter_refuses_before_writing_into_a_committable_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "nested" / "credentials.json"
    _git(monkeypatch, top=0, top_out="/repo\n", ignored=1)
    _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)

    with pytest.raises(creds.CredentialError):
        creds.enter("lane", target)

    assert not target.exists(), "the refusal must happen before the value lands anywhere"


def test_a_box_without_git_is_allowed_but_says_the_check_did_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    path = _write(tmp_path, _one_profile())

    def boom(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(creds.subprocess, "run", boom)

    assert creds.load("lane", path).label == "lane"
    assert "git not found" in capsys.readouterr().out


def test_an_endpoint_naming_another_host_than_its_mode_dials_is_refused(tmp_path: Path) -> None:
    """The endpoint field the owner asked for is allowed, but never as an inert copy of a hostname.

    He asked 2026-12-19 for the venue's endpoint to be visible in the file, and he is right that a file
    whose job is to say which account a run means should not hide where it points. What stays refused is
    the decorative version of that field -- the shape register entry F-8 already documents for the config
    layer, where ``base_url`` is read by nothing (``src/veda/adapters/factory.py:32-36`` drops it and
    ``alpaca_adapter.py:458`` picks the host from the ``paper`` flag). A host pasted here that disagrees
    with its own ``mode`` has to stop the run; otherwise the file would carry a claim that changes nothing
    and the next paste of it becomes the new place to be wrong.
    """
    path = _write(tmp_path, _one_profile(endpoint="https://api.alpaca.markets"))

    with pytest.raises(creds.CredentialError) as refused:
        creds.load("lane", path)

    message = str(refused.value)
    # Asserted on the expected host and the mode, not on the claimed host: ``api.alpaca.markets`` is a
    # substring of ``paper-api.alpaca.markets``, so naming both was an assertion that could not tell the
    # two apart (review round on PR #93).
    assert creds.PAPER_BASE_URL in message
    assert 'mode "paper"' in message


def test_an_endpoint_that_agrees_with_its_mode_is_accepted(tmp_path: Path) -> None:
    path = _write(tmp_path, _one_profile(endpoint="https://paper-api.alpaca.markets"))

    assert creds.load("lane", path).base_url == creds.PAPER_BASE_URL


def test_a_trailing_slash_on_the_endpoint_is_the_same_host(tmp_path: Path) -> None:
    path = _write(tmp_path, _one_profile(endpoint="https://paper-api.alpaca.markets/"))

    assert creds.load("lane", path).venue == "alpaca"


def test_the_suffix_the_venues_own_examples_teach_loads_and_dials_the_bare_host(
    tmp_path: Path,
) -> None:
    """The owner's paste has to work. This is the test his complaint about the first version produced.

    ``https://paper-api.alpaca.markets/v2`` is what Alpaca's own documentation writes, and the first version of
    this field refused it because it compared against a bare constant. The suffix is now removed rather than
    refused -- and the loaded profile carries the origin the trading code will dial, not the string from the file,
    because both consumers append their own ``v2``.
    """
    path = _write(tmp_path, _one_profile(endpoint="https://paper-api.alpaca.markets/v2"))

    profile = creds.load("lane", path)
    assert profile.base_url == "https://paper-api.alpaca.markets"


def test_the_endpoint_a_profile_declares_is_the_one_it_loads_with(tmp_path: Path) -> None:
    """Before this change ``base_url`` was a constant regardless of the file, so the field could not matter."""
    path = _write(tmp_path, _one_profile(endpoint="https://paper-api.alpaca.markets"))

    assert creds.load("lane", path).base_url == creds.PAPER_BASE_URL


@pytest.mark.parametrize(
    "claimed",
    [
        "https://paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets/",
        "https://paper-api.alpaca.markets/v2",
        "https://paper-api.alpaca.markets/v2/",
        # Case is not a second dialect: an uppercase suffix was the one shape the two copies still disagreed on.
        "https://paper-api.alpaca.markets/V2",
        "HTTPS://PAPER-API.alpaca.markets/v2",
        "https://paper-api.alpaca.markets/V2/",
        "  https://PAPER-API.alpaca.markets/v2  ",
        "https://api.alpaca.markets",
        "https://api.alpaca.markets/v2",
        "http://paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets:8443",
        "https://paper-api.alpaca.markets:bogus",
        "https://me:pwSECRETPW\uff03@paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets\uff03frag",
        "https://user:pw@paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets.evil.example",
        "https://evil.example",
        "https://paper-api.alpaca.markets/SECRET-PATH",
        "https://paper-api.alpaca.markets/v2/v2",
        "https://paper-api.alpaca.markets/v2?token=QUERY-SECRET-VALUE",
        "https://paper-api.alpaca.markets#frag",
        "not-a-url",
        "FAKE-SECRET-NOT-A-URL",
    ],
)
def test_the_loader_and_the_adapter_agree_on_every_endpoint_shape(claimed: str) -> None:
    """Two implementations of one rule, kept equal by measurement rather than by hope.

    The loader cannot import ``src`` -- it reads keys on a box where the service's dependencies are not installed
    -- so the rule is written twice. Every shape either both accept, returning the same origin, or both refuse.
    This is the test that makes the duplication survivable; without it the two drift and the file stops meaning
    what the trading code does.

    The shapes below are not decorative padding. The first version of this pin passed while the loader hand-split
    the string and discarded the remainder: it accepted a path, a query, a fragment and a doubled ``/v2`` that the
    adapter refused, and a review round had to find that. The diagnostic is assembled from verdict strings
    computed before the assert for the same reason -- an earlier revision named variables that were never assigned
    on the branch that raised, so the failure most worth reading crashed while formatting.
    """
    from src.veda.adapters.alpaca_adapter import TradingEndpointRefused, resolve_trading_base_url

    for money_mode in ("paper", "live"):
        expected = creds.MODE_BASE_URL[money_mode]
        paper = money_mode == "paper"

        try:
            loader_verdict = f"accept {creds.normalise_trading_endpoint('lane', claimed, Path('test'), money_mode)}"
        except creds.CredentialError:
            loader_verdict = "refuse"

        try:
            adapter_verdict = f"accept {resolve_trading_base_url(paper=paper, claimed=claimed)}"
        except TradingEndpointRefused:
            adapter_verdict = "refuse"

        assert loader_verdict == adapter_verdict, (
            f"{claimed!r} as {money_mode}: loader said {loader_verdict}, adapter said {adapter_verdict}"
        )
        if loader_verdict == f"accept {expected}":
            # Round trip: a value the rule accepts has to still be accepted after the rule has rewritten it, or
            # the normalised value stored in the file would be one the next load refuses.
            assert (
                creds.normalise_trading_endpoint("lane", expected, Path("test"), money_mode)
                == expected
            )


def test_a_plain_http_endpoint_is_refused_because_a_key_would_travel_unencrypted(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, _one_profile(endpoint="http://paper-api.alpaca.markets"))

    with pytest.raises(creds.CredentialError) as refused:
        creds.load("lane", path)

    assert "https://" in str(refused.value)


def test_the_two_host_constants_agree_with_the_adapter() -> None:
    """This file copies the two hosts because it must run without the service's dependencies.

    The adapter owns them. The copy is only safe while pinned, and F-8 is the record of what an unpinned
    second copy of a hostname becomes: a value nothing reads, printed as if it aimed something. A rename
    on either side has to make noise here the same day.
    """
    from src.veda.adapters.alpaca_adapter import AlpacaAdapter

    # The whole mapping, not the two hosts one at a time: a third mode added here would otherwise inherit
    # no comparison at all. What this cannot prove is where the SDK's own trading client goes -- that is
    # chosen by the ``paper=`` flag and pinned in ``tests/unit/veda/test_alpaca_live_guard.py``.
    assert creds.MODE_BASE_URL == {
        creds.PAPER_MODE: AlpacaAdapter.PAPER_TRADING_URL,
        creds.LIVE_MODE: AlpacaAdapter.LIVE_TRADING_URL,
    }


@pytest.mark.parametrize(
    "claimed,secret_fragment",
    [
        ("https://weaver:hunter2sup3rsecret@paper-api.alpaca.markets", "hunter2sup3rsecret"),
        ("https://paper-api.alpaca.markets/SECRET-PATH", "SECRET-PATH"),
        ("https://paper-api.alpaca.markets/v2/v2", "/v2/v2"),
        ("https://paper-api.alpaca.markets?token=QUERY-SECRET-VALUE", "QUERY-SECRET-VALUE"),
        # The case a review round found in the second version: with no ``://`` in the paste, the hand-split string's
        # leading token was printed as the offending scheme -- so a pasted secret went straight to the terminal.
        ("FAKE-SECRET-NOT-A-URL", "FAKE-SECRET-NOT-A-URL"),
        ("https://paper-api.alpaca.markets:bogus", "bogus"),
        ("https://me:pwSECRETPW\uff03@paper-api.alpaca.markets", "pwSECRETPW"),
    ],
)
def test_a_rejected_endpoint_does_not_echo_what_was_pasted_into_it(
    tmp_path: Path, claimed: str, secret_fragment: str
) -> None:
    """A refusal about a host prints the host we expected, never the string that arrived.

    The field is untrusted input the moment it is in the file, and a URL is a place people put credentials:
    ``https://user:hunter2@host`` is ordinary URL syntax. The CLI prints this refusal to stderr, so
    echoing the claim would move a secret out of a 600 file and into a terminal scrollback, a CI log, or
    the agent's context -- the line this module already draws by printing lengths instead of values. Two versions
    of this guard have echoed a piece of the claim anyway (PR #93: the whole value; PR #97: the leading token,
    whenever the paste had no scheme), which is why this is a table now rather than one case.
    """
    path = _write(tmp_path, _one_profile(endpoint=claimed))

    with pytest.raises(creds.CredentialError) as refused:
        creds.load("lane", path)

    message = str(refused.value)
    assert creds.PAPER_BASE_URL in message
    assert secret_fragment not in message, f"the refusal quoted the paste back: {message}"
    assert "weaver:" not in message

    # The chain too, not just the message: a bad port or an invalid netloc leaves the refused text in the
    # ``ValueError`` this refusal was raised next to, and a traceback prints that even when ``str(exc)`` is clean.
    chain = "".join(
        traceback.format_exception(type(refused.value), refused.value, refused.value.__traceback__)
    )
    # Case-folded for the same reason as the adapter's copy: the rule lowercases before parsing, so a chained
    # message carries the value in lower case and a case-sensitive assert would pass beside the leak.
    assert secret_fragment.lower() not in chain.lower(), (
        f"the exception chain leaked the paste: {chain}"
    )


def test_enter_accepts_a_mode_written_with_stray_spaces_and_capitals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The paste path has to normalise the mode the same way the loader does, or a typo crashes it.

    ``_require_paper_mode`` lower-cases and strips; the first version of the endpoint default looked the
    raw field up in ``MODE_BASE_URL``, so ``" PAPER "`` raised ``KeyError`` -- and raised it after both
    hidden prompts had been answered, the one place a crash is worst: the values are already typed and the
    file is left as it was.
    """
    entry = _one_profile()["lane"]
    entry.pop("endpoint", None)
    entry["mode"] = " PAPER "
    path = _write(tmp_path, {"lane": entry})
    _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)

    creds.enter("lane", path)

    saved = json.loads(path.read_text())
    assert saved["profiles"]["lane"]["api_key"] == FAKE_KEY
    assert saved["profiles"]["lane"]["endpoint"] == creds.PAPER_BASE_URL


def test_enter_refuses_an_endpoint_that_cannot_be_selected_before_it_asks_for_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Typing two hidden values into a profile that will be refused on load is a wasted paste."""
    path = _write(tmp_path, _one_profile(endpoint="https://api.alpaca.markets"))
    asked = _hidden(monkeypatch, FAKE_KEY, FAKE_SECRET)

    with pytest.raises(creds.CredentialError):
        creds.enter("lane", path)

    assert asked == [], "the refusal has to come before the prompts, not after them"


def test_the_sample_file_agrees_with_the_loader_about_which_mode_dials_which_host() -> None:
    """The example file is what a new box copies, so a host out of line there means a refusal on first use."""
    sample = json.loads((REPO / "scripts" / "devkit" / "credentials.example.json").read_text())

    for name, entry in sample["profiles"].items():
        assert entry["endpoint"] == creds.MODE_BASE_URL[entry["mode"]], name
