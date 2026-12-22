from scripts.benchmark_sessions import format_report, run_benchmark


def test_benchmark_sessions_reports_metrics_and_expected_query_plans():
    report = run_benchmark(n_sessions=60, iterations=3, warmup=1, seed=42)
    scenarios = report["scenarios"]

    assert set(scenarios) == {
        "public_default",
        "public_all_slots",
        "public_venue",
        "public_filters",
        "host_me",
    }

    expected_after_indexes = {
        "public_default": "ix_sessions_status_starts_at",
        "public_all_slots": "ix_sessions_status_starts_at",
        "public_venue": "ix_sessions_venue_status_starts_at",
        "host_me": "ix_sessions_host_starts_at",
    }

    for name, entry in scenarios.items():
        before = entry["before"]
        after = entry["after"]

        assert before["total"] == after["total"]
        assert before["p50_ms"] > 0
        assert before["p95_ms"] >= before["p50_ms"]
        assert after["p50_ms"] > 0
        assert after["p95_ms"] >= after["p50_ms"]

        before_select_plan = "\n".join(before["select_plan"])
        assert (
            "SCAN sessions" in before_select_plan
            or "USE TEMP B-TREE FOR ORDER BY" in before_select_plan
        ), before_select_plan

        if name in expected_after_indexes:
            after_select_plan = "\n".join(after["select_plan"])
            assert expected_after_indexes[name] in after_select_plan, after_select_plan
            assert "USE TEMP B-TREE FOR ORDER BY" not in after_select_plan, after_select_plan

    markdown = format_report(report)
    assert "EXPLAIN QUERY PLAN" in markdown
    assert "p50" in markdown
    assert "p95" in markdown
