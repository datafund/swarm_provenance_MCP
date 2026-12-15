"""The Docker image is published only from release tags, after approval (#330).

docker-publish.yml pushes ghcr.io/datafund/swarm-provenance-mcp only for a
pushed `v*.*.*` tag, in the GitHub environment `ghcr` (required reviewer),
after the Tests workflow has passed. `latest` moves only to the newest final
release. Pushes to main and pull requests still build and smoke-test the image
through tests.yml (`image-smoke`) without pushing it.

PyYAML is not a test dependency, so these checks read the workflow text with
regular expressions, as tests/test_workflow_action_pins.py does. The
workflows use block-style YAML only.
"""

import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
TAG_IF = "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"


@pytest.fixture(scope="module")
def workflow():
    return (WORKFLOWS / "docker-publish.yml").read_text()


@pytest.fixture(scope="module")
def tests_workflow():
    return (WORKFLOWS / "tests.yml").read_text()


def _on_block(text):
    match = re.search(r"(?ms)^on:\n(.*?)(?=^\S)", text)
    assert match, "no `on:` block"
    return match.group(1)


def _jobs(text):
    """Map each job name to its body (the lines indented under `jobs:`)."""
    body = re.search(r"(?ms)^jobs:\n(.*)", text).group(1)
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", body)
    }


def _push_jobs(text):
    return {name: job for name, job in _jobs(text).items() if "packages: write" in job}


@pytest.fixture(scope="module")
def push_job(workflow):
    jobs = _push_jobs(workflow)
    assert len(jobs) == 1, (
        f"expected exactly one job with packages: write, found {sorted(jobs)}"
    )
    return next(iter(jobs.values()))


# Triggers

def test_publish_triggers_only_on_version_tags(workflow):
    on = _on_block(workflow)
    tags = r"""(?m)^  push:\n    tags:\s*\[\s*["']v\*\.\*\.\*["']\s*\]\s*$"""
    assert re.search(tags, on), on
    assert "branches" not in on
    others = ("workflow_dispatch", "pull_request", "schedule", "workflow_run")
    for trigger in (*others, "release"):
        assert trigger not in on, trigger


def test_tests_workflow_builds_the_image_on_main_development_and_prs(tests_workflow):
    on = _on_block(tests_workflow)
    push = re.search(r"(?m)^  push:\n    branches:\s*\[([^\]]*)\]", on)
    assert push, on
    assert {b.strip() for b in push.group(1).split(",")} >= {"main", "development"}
    pr = re.search(r"(?m)^  pull_request:\n    branches:\s*\[([^\]]*)\]", on)
    assert pr, on
    assert {b.strip() for b in pr.group(1).split(",")} >= {"main", "development"}
    job = _jobs(tests_workflow)["image-smoke"]
    assert "docker build" in job
    assert "scripts/mcp_stdio_smoke.py" in job
    assert "push" not in job


def test_tests_workflow_header_does_not_say_main_is_left_out(tests_workflow):
    header = tests_workflow.split("\non:", 1)[0]
    assert "Pushes to main are not listed" not in header


# The push job

def test_push_job_runs_only_for_version_tags(push_job):
    assert re.search(rf"(?m)^    if: {re.escape(TAG_IF)}\s*$", push_job), push_job


def test_push_job_waits_in_the_ghcr_environment(push_job):
    env = re.search(r"(?ms)^    environment:\n(.*?)(?=^    \S)", push_job)
    assert env, "push job has no environment block"
    assert re.search(r"(?m)^      name: ghcr\s*$", env.group(1))
    url = (
        r"(?m)^      url: https://github\.com/datafund/swarm_provenance_MCP"
        r"/pkgs/container/swarm-provenance-mcp\s*$"
    )
    assert re.search(url, env.group(1))


def test_push_job_needs_the_tests(workflow, push_job):
    needs = re.search(r"(?m)^    needs:\s*(.+)$", push_job)
    assert needs, "push job has no needs"
    names = {n.strip() for n in needs.group(1).strip("[] ").split(",")}
    assert "tests" in names
    tests = _jobs(workflow)["tests"]
    assert re.search(r"(?m)^    uses: \./\.github/workflows/tests\.yml\s*$", tests)


def test_only_the_approved_job_can_write_packages(workflow):
    assert len(_push_jobs(workflow)) == 1
    top = workflow.split("\njobs:", 1)[0]
    assert "packages" not in top
    assert re.search(r"(?m)^permissions:\n  contents: read\n", workflow)


def test_push_job_checks_the_tag_is_on_main_before_building(push_job):
    order = [push_job.index(step) for step in (
        "actions/checkout@",
        "merge-base --is-ancestor",
        "docker/login-action@",
        "docker/metadata-action@",
        "docker/build-push-action@",
    )]
    assert order == sorted(order)
    assert "fetch-depth: 0" in push_job
    assert "origin/main" in push_job


def test_push_builds_amd64_and_arm64_from_the_tagged_commit(push_job):
    build = push_job[push_job.index("docker/build-push-action@"):]
    assert re.search(r"(?m)^\s+platforms: linux/amd64,linux/arm64\s*$", build)
    assert re.search(r"(?m)^\s+push: true\s*$", build)
    assert "tags: ${{ steps.meta.outputs.tags }}" in build


def test_workflow_says_the_pushed_image_is_rebuilt_and_arm64_is_not_started(workflow):
    assert re.search(r"(?i)rebuil", workflow)
    assert re.search(r"(?i)arm64 is (built but )?not started", workflow)


def test_releases_never_push_at_the_same_time(push_job):
    conc = re.search(r"(?ms)^    concurrency:\n(.*?)(?=^    \S|\Z)", push_job)
    assert conc, "push job has no concurrency block"
    assert re.search(r"(?m)^      group: \S+\s*$", conc.group(1))
    assert "${{ github.ref }}" not in conc.group(1), (
        "one group for every release, not one per tag"
    )
    assert re.search(r"(?m)^      cancel-in-progress: false\s*$", conc.group(1))
    # The default queue cancels a pending run when another one is queued.
    assert re.search(r"(?m)^      queue: max\s*$", conc.group(1))


# Image tags

def _meta_step(push_job):
    start = push_job.index("docker/metadata-action@")
    end = push_job.index("docker/build-push-action@")
    return push_job[start:end]


def test_metadata_tag_rules(push_job):
    meta = _meta_step(push_job)
    assert re.search(r"(?m)^\s+latest=false\s*$", meta) or re.search(
        r"flavor:\s*latest=false", meta
    )
    assert "type=semver" not in meta
    assert "type=sha" not in meta
    assert "is_default_branch" not in meta
    assert re.search(r"(?m)^\s+type=pep440,pattern=\{\{version\}\}\s*$", meta)
    assert re.search(
        r"(?m)^\s+type=pep440,pattern=\{\{major\}\}\.\{\{minor\}\},"
        r"enable=\$\{\{ steps\.release\.outputs\.newest_in_series == 'true' \}\}\s*$",
        meta,
    )
    latest = re.findall(r"(?m)^\s+type=raw,value=latest(.*)$", meta)
    assert latest == [",enable=${{ steps.release.outputs.latest == 'true' }}"], latest


def test_push_job_has_no_sha_tag(workflow):
    assert "type=sha" not in workflow
    assert "sha-" not in workflow


def _release_function(push_job):
    match = re.search(r"(?ms)^(\s*)release_info\(\) \{\n.*?^\1\}\n", push_job)
    assert match, "push job defines no release_info() function"
    return match.group(0)


@pytest.mark.parametrize(
    "tag, existing, final, series, latest",
    [
        ("v0.4.0", ["v0.3.2", "v0.4.0"], "true", "true", "true"),
        ("v0.4.0rc1", ["v0.3.2", "v0.4.0rc1"], "false", "false", "false"),
        # A backport on an older line moves its major.minor, not latest.
        ("v0.3.3", ["v0.3.2", "v0.3.3", "v0.4.0"], "true", "true", "false"),
        # A re-run of an older patch release moves neither.
        ("v0.3.1", ["v0.3.1", "v0.3.2"], "true", "false", "false"),
        ("v0.3.1", ["v0.3.1", "v0.3.2", "v0.4.0"], "true", "false", "false"),
        ("v0.10.0", ["v0.9.0", "v0.10.0"], "true", "true", "true"),
        ("v0.3.9", ["v0.3.9", "v0.3.10"], "true", "false", "false"),
        ("v1.3.0", ["v1.3.0", "v11.3.0", "v1.30.0"], "true", "true", "false"),
        ("v0.4.0", ["v0.4.0", "v0.5.0rc1", "v0.4.1rc1"], "true", "true", "true"),
        ("v1.0.0.post1", ["v1.0.0", "v1.0.0.post1"], "false", "false", "false"),
        ("v0.4.0", ["v0.4.0"], "true", "true", "true"),
    ],
)
def test_latest_and_series_only_for_the_newest_final_tag(
    push_job, tag, existing, final, series, latest
):
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    call = f'printf "%s\\n" {" ".join(existing)} | release_info {tag}\n'
    script = _release_function(push_job) + call
    result = subprocess.run(
        ["bash", "-c", "set -euo pipefail\n" + script],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [
        f"final={final}",
        f"newest_in_series={series}",
        f"latest={latest}",
    ]


def test_release_step_feeds_only_tags_on_main(push_job):
    feed = (
        r"""git tag -l --merged origin/main ['"]v\*['"] \| """
        r"""release_info "\$GITHUB_REF_NAME" >> "\$GITHUB_OUTPUT\""""
    )
    assert re.search(feed, push_job)
    assert re.search(r"(?m)^\s+id: release\s*$", push_job)
    # origin/main is fetched (and the tag checked against it) before.
    fetch = push_job.index("+refs/heads/main:refs/remotes/origin/main")
    check = push_job.index("merge-base --is-ancestor")
    assert fetch < check < push_job.index("id: release")


def _release_step_script(push_job):
    match = re.search(
        r"(?ms)^        id: release\n        run: \|\n(.*?)(?=^\n|^      - )", push_job
    )
    assert match, "no run block in the release step"
    return textwrap.dedent(match.group(1))


def test_release_step_ignores_final_tags_off_main(push_job, tmp_path):
    """Runs the step's script in a repository where v0.5.0 is on another branch."""
    if shutil.which("bash") is None or shutil.which("git") is None:
        pytest.skip("bash or git is not installed")

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
            cwd=tmp_path, check=True, capture_output=True, timeout=30,
        )

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "one")
    git("tag", "v0.4.0")
    git("checkout", "-q", "-b", "side")
    git("commit", "-q", "--allow-empty", "-m", "side")
    git("tag", "v0.5.0")
    git("checkout", "-q", "-")
    git("commit", "-q", "--allow-empty", "-m", "two")
    git("tag", "v0.4.1")
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    output = tmp_path / "github_output"
    result = subprocess.run(
        ["bash", "-c", _release_step_script(push_job)],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ["PATH"], "GITHUB_REF_NAME": "v0.4.1",
             "GITHUB_OUTPUT": str(output)},
    )
    assert result.returncode == 0, result.stderr
    assert output.read_text().split() == [
        "final=true", "newest_in_series=true", "latest=true",
    ]


def test_every_action_is_pinned(workflow):
    uses = re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)(.*)$", workflow)
    assert uses
    for action, rest in uses:
        if action.startswith("./"):
            continue
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s*# v\d+(\.\d+)*", rest), (action, rest)


# Documentation

def test_releasing_documents_the_ghcr_approval():
    text = (ROOT / "RELEASING.md").read_text()
    steps = text.split("## Release steps", 1)[1].split("\n## ", 1)[0]
    assert "`ghcr`" in steps
    setup = text.split("## One-time setup", 1)[1]
    entry = (
        r"(?m)^   - `ghcr`: required reviewer, "
        r"deployments only from tags matching `v\*\.\*\.\*`"
    )
    assert re.search(entry, setup)
    assert re.search(r"(?i)rebuil", text)
    assert re.search(r"(?i)arm64 is (built but )?not started", text)


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "CLAUDE.md",
        "TESTING.md",
        "RELEASING.md",
        "docker/mcp-registry/readme.md",
        "skills/swarm-provenance-mcp/SKILL.md",
        ".github/workflows/publish.yml",
        ".github/workflows/tests.yml",
    ],
)
def test_no_doc_says_main_publishes_the_image(path):
    text = (ROOT / path).read_text()
    for stale in (
        "every push to `main` and on version tags",
        "| Push to `main` |",
        "`latest` is built from `main`",
        "sha-<",
        "inside `docker-publish.yml`",
        "at the same\n      # time",
        "from the same tagged commit and the layer cache",
        "A queued release waits; it is not cancelled",
    ):
        assert stale not in text, f"{path}: {stale!r}"
