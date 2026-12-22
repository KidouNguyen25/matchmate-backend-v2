from scripts.benchmark_matching import format_report, run_benchmark


def test_benchmark_matching_reports_metrics_and_matches_legacy():
    report = run_benchmark(sizes=(10, 25), iterations=5, warmup=1, seed=42)
    scenarios = report["scenarios"]

    assert set(scenarios) == {"doubles_late_match", "doubles_random_mixed"}

    for scenario_name, per_size in scenarios.items():
        assert set(per_size) == {"10", "25"}
        for entry in per_size.values():
            dp = entry["dp"]
            legacy = entry["legacy"]

            assert entry["exact_match"] is True
            assert dp["member_ids"] == legacy["member_ids"]
            assert dp["p50_ms"] > 0
            assert dp["p95_ms"] >= dp["p50_ms"]
            assert legacy["p50_ms"] > 0
            assert legacy["p95_ms"] >= legacy["p50_ms"]

            if scenario_name == "doubles_late_match":
                assert dp["member_ids"] is not None
                assert len(dp["member_ids"]) == 4

    markdown = format_report(report)
    assert "doubles_late_match" in markdown
    assert "doubles_random_mixed" in markdown
    assert "p50" in markdown
    assert "p95" in markdown
    assert "Speedup" in markdown
