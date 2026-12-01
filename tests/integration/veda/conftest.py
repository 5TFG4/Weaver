"""Shared plumbing for the venue lane's own directory."""

from __future__ import annotations

from typing import Any

# The venue lane has been spending real paper orders since it exists and no line of any log has ever said how
# many; twice this week we read our own logs and stated the number wrong. The first attempt printed it from a
# fixture teardown and the number never appeared anywhere -- pytest echoes captured output only for tests that
# fail, so a print inside a passing test is not an observation. The terminal summary is not captured, which is
# why the counter and its report live here rather than in the test module.


def pytest_configure(config: Any) -> None:
    config._venue_lane_spend = {"orders": 0, "cleanup": 0, "account_note": ""}


def lane_spend(config: Any) -> dict[str, int]:
    """The counter the adapter fixture increments. Reached through config, not through an import."""
    return config._venue_lane_spend


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: Any) -> None:
    spend = getattr(config, "_venue_lane_spend", None)
    if spend is None:  # pragma: no cover - pytest_configure always runs first
        return
    terminalreporter.write_line(
        f"[lane-spend] 本次车道累计：{spend['orders']} 笔下单/平仓（被计数包裹的调用；"
        f"未走适配器的路径不计入），{spend['cleanup']} 次收尾全账户清理（会撤销并平掉整个账户）"
    )
    # The cleanup is account-wide, so the count alone is not the fact that matters: the reader needs to
    # know WHICH account was emptied. This line answers "was the account I was watching wiped?" from the
    # lane log, without anyone opening a workflow file. Venue-returned fields only, plus our own base URL
    # labelled as ours -- and no credential of any kind, not even a fragment of one.
    terminalreporter.write_line(
        f"[lane-account] 被清理的账户：{spend['account_note'] or '未执行（没有用例真正连上券商）'}"
    )
