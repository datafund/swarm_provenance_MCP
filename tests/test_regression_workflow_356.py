"""Guards for issue #356: the nightly regression workflow.

regression_tests.yml runs on a schedule and on a manual run only. It tests the
newest versions that the ranges in pyproject.toml allow, keeps the audit of
uv.lock, fails on every failed job and reports a failed run in one issue. A
weekly cron checks that the nightly run still happens.

PyYAML is not a test dependency, so these checks read the file line by line.
The workflows use block-style YAML only.
"""

import re

from tests.test_lockfile_329 import WORKFLOWS_DIR, _jobs, _run_commands

WORKFLOW = WORKFLOWS_DIR / "regression_tests.yml"
NIGHTLY_CRON = "0 2 * * *"
WEEKLY_CRON = "0 6 * * 1"
TEST_JOBS = [
    "smoke-tests",
    "performance-tests",
    "compatibility-tests",
    "version-ranges",
    "security-audit",
    "docker-tests",
]


def _text():
    return WORKFLOW.read_text()


def _top_level_block(text, key):
    """Return the lines under a top-level key, up to the next top-level key."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"^{key}:", line))
    block = []
    for line in lines[start + 1 :]:
        if re.match(r"^\S", line):
            break
        block.append(line)
    return "\n".join(block)


def _job(name):
    jobs = _jobs(_text())
    assert name in jobs, f"regression_tests.yml has no job {name}"
    return jobs[name]


def _job_if(body):
    m = re.search(r"^    if:\s*(.+)$", body, re.M)
    return m.group(1) if m else ""


def _needs(body):
    m = re.search(r"^    needs:\s*\[([^\]]*)\]", body, re.M)
    assert m, "needs must be a one-line list"
    return {n.strip() for n in m.group(1).split(",")}


def test_triggers_are_schedule_and_dispatch_only():
    on = _top_level_block(_text(), "on")
    triggers = set(re.findall(r"^  ([\w-]+):", on, re.M))
    assert triggers == {"schedule", "workflow_dispatch"}, triggers
    crons = re.findall(r"cron:\s*'([^']+)'", on)
    assert crons == [NIGHTLY_CRON, WEEKLY_CRON], crons


def test_default_permissions_are_read_only():
    perms = _top_level_block(_text(), "permissions")
    assert re.findall(r"^  ([\w-]+):\s*(\w+)", perms, re.M) == [("contents", "read")]


def test_only_report_failure_may_write_issues():
    for name, body in _jobs(_text()).items():
        writes = re.search(r"^\s+issues:\s*write\b", body, re.M)
        if name == "report-failure":
            assert writes, "report-failure needs `issues: write`"
        else:
            assert not writes, f"{name} must not get `issues: write`"


def test_no_step_can_hide_a_failure():
    text = _text()
    assert "continue-on-error" not in text
    for name, body in _jobs(text).items():
        for command in _run_commands(body):
            assert not re.search(r"\|\|\s*(true|echo)\b", command), (name, command)
        assert not re.search(r"\|\|\s*(true|echo)\b", body), name


def test_bandit_fails_on_medium_severity():
    commands = list(_run_commands(_job("security-audit")))
    bandit = [c for c in commands if "bandit" in c]
    assert bandit == [
        "uv run --no-sync bandit -r swarm_provenance_mcp/ --severity-level medium"
    ], bandit


def test_security_audit_still_audits_the_lock():
    commands = list(_run_commands(_job("security-audit")))
    assert any(c.startswith("uv sync --locked") for c in commands)
    assert any("pip-audit --locked" in c for c in commands)


def test_integration_tests_job_is_gone():
    assert "integration-tests" not in _jobs(_text())


def test_version_ranges_installs_without_the_lock():
    body = _job("version-ranges")
    commands = list(_run_commands(body))
    installs = [c for c in commands if c.startswith("uv sync")]
    assert len(installs) == 1, installs
    assert "--upgrade" in installs[0].split()
    assert "--locked" not in installs[0] and "--frozen" not in installs[0]
    assert "--extra test" in installs[0]
    assert re.search(r"python-version:\s*\['3\.10', '3\.13'\]", body)
    assert 'uv run --no-sync pytest -m "not docker"' in commands


def test_test_jobs_skip_the_weekly_cron():
    for name in TEST_JOBS + ["test-results"]:
        condition = _job_if(_job(name))
        assert f"github.event.schedule != '{WEEKLY_CRON}'" in condition, name


def test_summary_fails_when_any_job_fails():
    body = _job("test-results")
    assert _needs(body) == set(TEST_JOBS)
    assert "contains(needs.*.result, 'failure')" in body
    assert "contains(needs.*.result, 'cancelled')" in body
    assert "exit 1" in body


def test_schedule_check_fails_on_an_old_nightly_run():
    body = _job("schedule-check")
    condition = _job_if(body)
    assert f"github.event.schedule == '{WEEKLY_CRON}'" in condition
    assert "workflow_dispatch" in condition
    assert re.search(r"^\s+actions:\s*read\b", body, re.M)
    assert re.search(r"^\s+MAX_AGE_DAYS:\s*2\s*$", body, re.M)
    assert "--event schedule" in body
    # The weekly run is itself a scheduled run; it must not count.
    assert "env.RUN_ID" in body
    assert "exit 1" in body


def test_report_failure_keeps_one_issue():
    body = _job("report-failure")
    assert _needs(body) == set(TEST_JOBS) | {"test-results", "schedule-check"}
    condition = _job_if(body)
    assert "!cancelled()" in condition
    assert "contains(needs.*.result, 'failure')" in condition
    assert re.search(r"^\s+TITLE:\s*Nightly regression workflow is failing\s*$", body, re.M)
    # Exact title match, not a fuzzy search.
    assert "select(.title == env.TITLE)" in body
    assert "gh issue comment" in body and "gh issue create" in body
    # Event values reach the script through env, never inline.
    script = body.split("run: |", 1)[1]
    assert "${{" not in script
