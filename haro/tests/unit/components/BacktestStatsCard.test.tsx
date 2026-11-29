/**
 * BacktestStatsCard Tests
 */

import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { BacktestStatsCard } from "../../../src/components/runs/BacktestStatsCard";
import { mockBacktestResult } from "../../mocks/handlers";

describe("BacktestStatsCard", () => {
  it("renders key statistics from result", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.getByTestId("backtest-stats")).toBeInTheDocument();
    expect(screen.getByText("Statistics")).toBeInTheDocument();
    expect(screen.getByText("Final Equity")).toBeInTheDocument();
    expect(screen.getByText("Total Return")).toBeInTheDocument();
    expect(screen.getByText("Sharpe Ratio")).toBeInTheDocument();
    expect(screen.getByText("Max Drawdown")).toBeInTheDocument();
  });

  it("displays formatted stat values", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    // Total Return: stats.total_return_pct = 5.0 → "5.00%"
    expect(screen.getByText("5.00%")).toBeInTheDocument();
    // Sharpe Ratio: 1.23
    expect(screen.getByText("1.23")).toBeInTheDocument();
    // Max Drawdown: stats.max_drawdown_pct = -2.0 → "-2.00%"
    expect(screen.getByText("-2.00%")).toBeInTheDocument();
    // Total Trades: 5
    expect(screen.getByText("5")).toBeInTheDocument();
    // Win Rate: stats.win_rate = 60.0 → "60.00%"
    expect(screen.getByText("60.00%")).toBeInTheDocument();
  });

  it("displays bars processed", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.getByText("100")).toBeInTheDocument(); // bars
  });

  // D5 removes three metrics that were never computed: the backend emitted a constant
  // 0 for each, so the card was rendering a placeholder under a label that implied a
  // measurement. Deleting the field is only half of it — the tile has to go too, and
  // these assertions are what keep it gone.
  it("shows no duration tile, because simulation_duration_ms was never measured", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.queryByText("Duration")).not.toBeInTheDocument();
    expect(screen.queryByText("1.2s")).not.toBeInTheDocument();
  });

  it("shows no annualized return, because it was never computed", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.queryByText("Annualized Return")).not.toBeInTheDocument();
    // 8.5 is the mock's annualized_return; it must not appear as a value either.
    expect(screen.queryByText("8.50%")).not.toBeInTheDocument();
  });

  it("shows no bars-in-position tile, because it was never computed", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.queryByText("Bars In Position")).not.toBeInTheDocument();
  });

  it("renders only metrics the backend actually produces", () => {
    const { container } = render(<BacktestStatsCard result={mockBacktestResult} />);

    const labels = Array.from(container.querySelectorAll("p.text-slate-400")).map(
      (node) => node.textContent,
    );

    expect(labels).toEqual([
      "Final Equity",
      "Total Return",
      "Sharpe Ratio",
      "Max Drawdown",
      "Total Trades",
      "Win Rate",
      "Bars Processed",
    ]);
  });

  // D4 honesty gate: the banner is on screen, not only in a log line.  The exact text is
  // pinned here and in tests/unit/glados/routes/test_runs.py::
  // TestResultsEndpoint::test_result_carries_the_declared_source_banner, so a "verified"
  // branch cannot be added on one side without breaking the other side's test.
  it("shows the provenance banner in full", () => {
    render(<BacktestStatsCard result={mockBacktestResult} />);

    expect(screen.getByTestId("source-label")).toHaveTextContent(
      "declared source: coinbase (unverified)",
    );
  });

  it("shows the unknown banner when nothing was declared", () => {
    render(
      <BacktestStatsCard
        result={{
          ...mockBacktestResult,
          source_label: "declared source: unknown (unverified)",
        }}
      />,
    );

    expect(screen.getByTestId("source-label")).toHaveTextContent(
      "declared source: unknown (unverified)",
    );
  });

  it("never renders a verified claim anywhere in the card", () => {
    const { container } = render(<BacktestStatsCard result={mockBacktestResult} />);

    const text = container.textContent ?? "";
    expect(text).toContain("declared source: coinbase (unverified)");
    expect(text.replace(/\(unverified\)/g, "")).not.toMatch(/verified/);
  });
});
