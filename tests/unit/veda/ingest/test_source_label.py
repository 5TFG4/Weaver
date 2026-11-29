"""Provenance label: there is no verified branch (D4-proposal v3, v2-delta row 2).

``ON CONFLICT DO NOTHING`` (``bar_repository.py:96-98``) keeps pre-existing rows, so no probe over one
fetch can bind a source to what a later backtest reads.  The banner therefore says *unverified* for
every source, always; ``pre_existing_unknown`` stays a report signal only.
"""

from __future__ import annotations

from datetime import UTC, datetime

from src.veda.ingest import IngestReport, source_banner

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def make_report(**overrides: object) -> IngestReport:
    fields: dict[str, object] = {
        "source": "coinbase",
        "symbol": "BTC/USD",
        "timeframe": "1h",
        "start": NOW,
        "end": NOW,
        "requested": 10,
        "inserted": 10,
        "existing": 0,
        "pre_existing_unknown": 0,
        "missing_intervals": 0,
        "fetched_at": NOW,
    }
    fields.update(overrides)
    return IngestReport(**fields)  # type: ignore[arg-type]


class TestSourceBanner:
    def test_banner_text(self) -> None:
        assert source_banner("coinbase") == "declared source: coinbase (unverified)"

    def test_missing_source_says_unknown_and_stays_unverified(self) -> None:
        assert source_banner(None) == "declared source: unknown (unverified)"

    def test_a_hand_written_source_is_still_unverified(self) -> None:
        """A hand-written data_source cannot buy itself a verified label."""
        banner = source_banner("my own spreadsheet")
        assert banner == "declared source: my own spreadsheet (unverified)"

    def test_there_is_no_verified_branch(self) -> None:
        for source in ("coinbase", "alpaca", None, "unknown"):
            banner = source_banner(source)
            assert banner.endswith("(unverified)")
            assert "verified" not in banner.replace("(unverified)", "")


class TestReportLabel:
    def test_clean_fetch_is_still_unverified(self) -> None:
        """pre_existing_unknown == 0 proves nothing about a later, wider backtest."""
        assert make_report().source_label == "declared source: coinbase (unverified)"

    def test_dirty_fetch_uses_the_same_label(self) -> None:
        report = make_report(inserted=0, existing=10, pre_existing_unknown=10)
        assert report.source_label == "declared source: coinbase (unverified)"

    def test_probe_stays_a_number_not_a_certification(self) -> None:
        report = make_report(pre_existing_unknown=3)
        assert report.pre_existing_unknown == 3
        assert not hasattr(report, "verified")
