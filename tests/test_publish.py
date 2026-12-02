"""PyPI publishing: the archive check script and the publish workflow."""

import importlib.util
import io
import re
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_dist.py"
WORKFLOW = ROOT / ".github" / "workflows" / "publish.yml"


@pytest.fixture(scope="module")
def check_dist():
    spec = importlib.util.spec_from_file_location("check_dist", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


METADATA = """Metadata-Version: 2.4
Name: {name}
Version: {version}
"""


def _metadata(version, name="swarm-provenance-mcp"):
    return METADATA.format(name=name, version=version)


REQUIRED = (
    "swarm_provenance_mcp/server.py",
    "swarm_provenance_mcp/SKILLS.md",
    "swarm_provenance_mcp/chain/abi/DataProvenance.json",
)


def _write_wheel(dist, version="0.3.0",
                 entry_point="swarm-provenance-mcp = swarm_provenance_mcp.server:main_sync", extra_files=(), omit=(),
                 name="swarm-provenance-mcp"):
    info = f"swarm_provenance_mcp-{version}.dist-info"
    path = dist / f"swarm_provenance_mcp-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr("swarm_provenance_mcp/__init__.py", "")
        for required in REQUIRED:
            if required not in omit:
                wheel.writestr(required, "")
        wheel.writestr(f"{info}/METADATA", _metadata(version, name))
        wheel.writestr(f"{info}/entry_points.txt", f"[console_scripts]\n{entry_point}\n")
        for extra in extra_files:
            wheel.writestr(extra, "")
    return path


def _write_sdist(dist, version="0.3.0", extra_files=(), omit=(), name="swarm-provenance-mcp"):
    prefix = f"swarm_provenance_mcp-{version}"
    path = dist / f"{prefix}.tar.gz"
    files = {f"{prefix}/PKG-INFO": _metadata(version, name),
             f"{prefix}/swarm_provenance_mcp/__init__.py": ""}
    files.update({f"{prefix}/{name}": "" for name in REQUIRED if name not in omit})
    files.update({f"{prefix}/{name}": "" for name in extra_files})
    with tarfile.open(path, "w:gz") as sdist:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            sdist.addfile(member, io.BytesIO(data))
    return path


def _problems(check_dist, dist, tag=None):
    return check_dist.check(dist, tag, out=lambda *_: None)


def test_clean_build_passes(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, extra_files=(".env.example", "README.md"))
    assert _problems(check_dist, tmp_path, "v0.3.0") == []


def test_tag_must_equal_the_built_version(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path, "v0.3.1") == ["tag v0.3.1 does not match the built version 0.3.0"]
    assert _problems(check_dist, tmp_path, "0.3.0") == ["tag '0.3.0' does not start with 'v'"]


def test_wheel_and_sdist_versions_must_agree(check_dist, tmp_path):
    _write_wheel(tmp_path, version="0.3.0")
    _write_sdist(tmp_path, version="0.2.0")
    assert any("differs from sdist version 0.2.0" in p for p in _problems(check_dist, tmp_path))


@pytest.mark.parametrize("name", [
    ".env", ".env.local", ".env.production", "config/.env.test",
    "wallet.key", "swarm_provenance_mcp/signer.key",
    ".claude/settings.json", ".claude/settings.local.json",
    "tests/test_integration.py", "tests/conftest.py", "user-tests/test_live.py",
])
def test_forbidden_files_fail_in_either_archive(check_dist, tmp_path, name):
    for archive in ("sdist", "wheel"):
        dist = tmp_path / archive
        dist.mkdir()
        _write_wheel(dist, extra_files=(name,) if archive == "wheel" else ())
        _write_sdist(dist, extra_files=(name,) if archive == "sdist" else ())
        problems = _problems(check_dist, dist)
        assert len(problems) >= 1, (archive, name)
        assert all("must not ship" in p for p in problems), problems


@pytest.mark.parametrize("name", [".env.example", "swarm_provenance_mcp/keys.py", "docs/testing.md"])
def test_allowed_files_pass(check_dist, tmp_path, name):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, extra_files=(name,))
    assert _problems(check_dist, tmp_path) == []


@pytest.mark.parametrize("missing", REQUIRED)
def test_required_files_must_be_in_the_wheel(check_dist, tmp_path, missing):
    _write_wheel(tmp_path, omit=(missing,))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_mcp-0.3.0-py3-none-any.whl: {missing} is missing"]


@pytest.mark.parametrize("missing", REQUIRED)
def test_required_files_must_be_in_the_sdist(check_dist, tmp_path, missing):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, omit=(missing,))
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_mcp-0.3.0.tar.gz: swarm_provenance_mcp-0.3.0/{missing} is missing"]


def test_required_file_outside_the_sdist_prefix_does_not_count(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, omit=("swarm_provenance_mcp/server.py",))
    with tarfile.open(next(tmp_path.glob("*.tar.gz")), "r:gz") as sdist:
        members = [(m, sdist.extractfile(m).read() if m.isfile() else None) for m in sdist.getmembers()]
    with tarfile.open(next(tmp_path.glob("*.tar.gz")), "w:gz") as sdist:
        for member, data in members:
            sdist.addfile(member, io.BytesIO(data) if data is not None else None)
        stray = tarfile.TarInfo("other-0.3.0/swarm_provenance_mcp/server.py")
        sdist.addfile(stray, io.BytesIO(b""))
    assert any("swarm_provenance_mcp-0.3.0/swarm_provenance_mcp/server.py is missing" in p
               for p in _problems(check_dist, tmp_path))


@pytest.mark.parametrize("name", ["swarm-provenance", "swarm-provenance-cli", ""])
def test_the_distribution_name_must_be_swarm_provenance_mcp(check_dist, tmp_path, name):
    _write_wheel(tmp_path, name=name)
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"the wheel's distribution name is {name!r}, expected 'swarm-provenance-mcp'"]


@pytest.mark.parametrize("name", ["swarm-provenance", ""])
def test_the_sdist_distribution_name_must_be_swarm_provenance_mcp(check_dist, tmp_path, name):
    """The sdist's PKG-INFO is checked too, not only the wheel's METADATA."""
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, name=name)
    assert _problems(check_dist, tmp_path) == [
        f"the sdist's distribution name is {name!r}, expected 'swarm-provenance-mcp'"]


def test_the_command_must_be_declared(check_dist, tmp_path):
    _write_wheel(tmp_path, entry_point="other = swarm_provenance_mcp.server:main_sync")
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        "the wheel does not declare the command: swarm-provenance-mcp = swarm_provenance_mcp.server:main_sync"]


def test_needs_exactly_one_wheel_and_one_sdist(check_dist, tmp_path):
    assert "found 0 wheel(s) and 0 sdist(s)" in _problems(check_dist, tmp_path)[0]
    _write_wheel(tmp_path, version="0.3.0")
    _write_wheel(tmp_path, version="0.3.1")
    _write_sdist(tmp_path)
    assert "found 2 wheel(s) and 1 sdist(s)" in _problems(check_dist, tmp_path)[0]


def test_main_exit_code(check_dist, tmp_path, capsys):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path)
    assert check_dist.main([str(tmp_path), "--tag", "v0.3.0"]) == 0
    assert check_dist.main([str(tmp_path), "--tag", "v9.9.9"]) == 1
    assert "does not match" in capsys.readouterr().err


def test_sdist_leaves_out_tests_and_settings():
    """setuptools adds tests/test*.py to an sdist unless MANIFEST.in prunes it."""
    lines = (ROOT / "MANIFEST.in").read_text().splitlines()
    assert "prune tests" in lines
    assert "prune user-tests" in lines
    assert "prune .claude" in lines


# The publish workflow. PyPI's trusted publisher is configured with the file
# name and the environment name, so both are fixed.

@pytest.fixture(scope="module")
def workflow():
    return WORKFLOW.read_text()


def _job(workflow, name):
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", workflow)
    assert match, name
    return match.group(1)


def test_every_action_is_pinned_to_a_commit_sha(workflow):
    uses = re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)(.*)$", workflow)
    assert uses
    for action, rest in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s*# v\d+(\.\d+)*", rest), (action, rest)


def test_triggers_are_version_tags_and_manual_runs(workflow):
    on = re.search(r"(?ms)^on:\n(.*?)(?=^\S)", workflow).group(1)
    assert re.search(r'tags:\s*\["v\*\.\*\.\*"\]', on)
    assert "branches" not in on
    assert "workflow_dispatch" in on


def test_default_token_is_read_only(workflow):
    assert re.search(r"(?m)^permissions:\n  contents: read\n", workflow)


def test_pypi_job_uses_the_pypi_environment_and_oidc_only(workflow):
    job = _job(workflow, "publish")
    assert re.search(r"(?m)^    environment:\n      name: pypi\n", job)
    assert re.search(r"(?m)^    if: github\.event_name == 'push' && startsWith\(github\.ref, 'refs/tags/v'\)", job)
    permissions = re.search(r"(?ms)^    permissions:\n(.*?)(?=^    \S)", job).group(1)
    assert [line.split("#")[0].strip() for line in permissions.splitlines()] == ["id-token: write"]
    assert "needs: build" in job
    assert "pypa/gh-action-pypi-publish@" in job
    assert "repository-url" not in job
    assert "password" not in workflow and "secrets." not in workflow


def test_testpypi_job_runs_only_on_manual_request(workflow):
    job = _job(workflow, "publish-testpypi")
    assert re.search(r"(?m)^    if: github\.event_name == 'workflow_dispatch' && inputs\.testpypi$", job)
    assert re.search(r"(?m)^      name: testpypi$", job)
    assert "repository-url: https://test.pypi.org/legacy/" in job


def test_build_job_checks_before_upload(workflow):
    job = _job(workflow, "build")
    order = [job.index(step) for step in (
        "merge-base --is-ancestor",
        "python -m build",
        "twine check --strict dist/*",
        'scripts/check_dist.py dist --tag "$GITHUB_REF_NAME"',
        "actions/upload-artifact@",
    )]
    assert order == sorted(order)
    assert "origin/main" in job
    assert "id-token" not in job


def test_publish_comment_does_not_call_the_main_check_a_security_boundary(workflow):
    header = workflow.split("\nname:", 1)[0]
    assert "required reviewers" in header
    assert "ruleset" in header
    assert re.search(r"(?i)mistake", header)


# The packaging check on every pull request (tests.yml)

@pytest.fixture(scope="module")
def tests_workflow():
    return (ROOT / ".github" / "workflows" / "tests.yml").read_text()


def test_pull_requests_run_the_package_check(tests_workflow):
    assert re.search(r"(?ms)^on:\n.*?^  pull_request:", tests_workflow)
    job = _job(tests_workflow, "package")
    assert "id-token" not in job
    assert "python -m build" in job
    assert "twine check --strict dist/*" in job
    assert re.search(r"python scripts/check_dist\.py dist\s*$", job, re.M)
    assert "--tag" not in job
    for action in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", job):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action


def test_release_steps_are_documented():
    text = (ROOT / "RELEASING.md").read_text()
    for step in ("pyproject.toml", "git tag", "pypi", "TestPyPI", "ghcr.io/datafund/swarm-provenance-mcp"):
        assert step in text, step


# The MCP Registry listing (server.json) and the publish job

REGISTRY_NAME = "io.github.datafund/swarm-provenance-mcp"


@pytest.fixture(scope="module")
def server_json():
    import json
    return json.loads((ROOT / "server.json").read_text())


def _project_version():
    match = re.search(r'(?m)^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text())
    return match.group(1)


def test_server_json_names_the_package_version_everywhere(server_json):
    """A release bump must update server.json too, or the registry job fails on the tag."""
    version = _project_version()
    assert server_json["version"] == version
    packages = {p["registryType"]: p for p in server_json["packages"]}
    assert set(packages) == {"pypi", "oci"}
    assert packages["pypi"]["identifier"] == "swarm-provenance-mcp"
    assert packages["pypi"]["version"] == version
    assert packages["oci"]["identifier"] == f"ghcr.io/datafund/swarm-provenance-mcp:{version}"
    for package in packages.values():
        assert package["transport"] == {"type": "stdio"}


def test_server_json_metadata(server_json):
    assert server_json["name"] == REGISTRY_NAME
    assert server_json["$schema"].startswith("https://static.modelcontextprotocol.io/schemas/")
    assert len(server_json["description"]) <= 100  # registry limit
    assert server_json["repository"] == {"url": "https://github.com/datafund/swarm_provenance_MCP", "source": "github"}
    for package in server_json["packages"]:
        secrets = [v["name"] for v in package.get("environmentVariables", []) if v.get("isSecret")]
        assert secrets == ["PROVENANCE_WALLET_KEY"]


def test_package_ownership_proofs_name_the_registry_entry():
    """The registry checks a plain mcp-name line in the PyPI README and a label in the image."""
    readme_lines = (ROOT / "README.md").read_text().splitlines()
    assert f"mcp-name: {REGISTRY_NAME}" in readme_lines
    assert f'io.modelcontextprotocol.server.name="{REGISTRY_NAME}"' in (ROOT / "Dockerfile").read_text()


def test_registry_job_runs_after_pypi_with_oidc_and_a_verified_publisher(workflow):
    job = _job(workflow, "registry")
    assert "needs: publish" in job
    assert re.search(r"(?m)^    if: github\.event_name == 'push' && startsWith\(github\.ref, 'refs/tags/v'\)", job)
    permissions = re.search(r"(?ms)^    permissions:\n(.*?)(?=^    \S)", job).group(1)
    assert sorted(line.split("#")[0].strip() for line in permissions.splitlines() if line.strip()) == [
        "contents: read", "id-token: write"]
    assert re.search(r"(?m)^      MCP_PUBLISHER_VERSION: v\d+\.\d+\.\d+$", job)
    order = [job.index(step) for step in (
        "server.json versions",
        "https://pypi.org/pypi/swarm-provenance-mcp/",
        "cosign verify-blob",
        "./mcp-publisher login github-oidc",
        "./mcp-publisher publish",
    )]
    assert order == sorted(order)


def test_homepage_is_the_toolkit_hub_repository(server_json):
    """The toolkit's homepage is the hub repo, not the web app (decided 2026-12-02)."""
    hub = "https://github.com/datafund/provenance"
    assert server_json["websiteUrl"] == hub
    assert f'Homepage = "{hub}"' in (ROOT / "pyproject.toml").read_text()
