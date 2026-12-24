"""Guards for issue #329: development, CI and the image install from uv.lock.

The published package keeps the version ranges in pyproject.toml. uv.lock
holds the exact versions (with hashes) that CI, local development and the
Docker image install, so two runs of the same commit get the same packages.

PyYAML is not a test dependency, so the workflow checks read the files line by
line. The workflows use block-style YAML only.
"""

import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: pytest depends on tomli there.
    import tomli as tomllib

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCKFILE = REPO_ROOT / "uv.lock"
PYPROJECT = REPO_ROOT / "pyproject.toml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
DOCKERFILE = REPO_ROOT / "Dockerfile"
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"
RELEASING = REPO_ROOT / "RELEASING.md"

# The uv release that made uv.lock. CI, the Dockerfile and the docs use the
# same version, so a lock made locally and the CI check agree.
UV_VERSION = "0.13.14"
# The setup-uv SHA and version comment are left to Dependabot;
# test_workflow_action_pins.py checks the pin itself.
SETUP_UV_RE = re.compile(r"astral-sh/setup-uv@[0-9a-f]{40} # v\d+\.\d+\.\d+")
# Any exact pin, so a Dependabot update of the `ci` group keeps passing.
PIP_AUDIT_RE = re.compile(r"^pip-audit==\d+(\.\d+)*$")
# Files that name the uv version (uv.lock does not). RELEASING.md lists them.
UV_VERSION_FILES = [
    "Dockerfile",
    ".github/workflows/tests.yml",
    ".github/workflows/regression_tests.yml",
    ".github/workflows/publish.yml",
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "RELEASING.md",
    "tests/test_lockfile_329.py",
]

# Jobs that install the package and its test tools: all of them use the lock.
# regression_tests.yml's version-ranges job is not listed on purpose: it tests
# the newest versions that the ranges in pyproject.toml allow (issue #356).
LOCKED_JOBS = {
    "tests.yml": ["unit"],
    "regression_tests.yml": [
        "smoke-tests",
        "performance-tests",
        "compatibility-tests",
        "security-audit",
        "docker-tests",
    ],
}

# pip installs that may stay outside the lock, by (workflow, job).
# install-smoke proves that the published version ranges install from PyPI
# into a clean venv, the way a user installs the package. Installing it from
# the lock would no longer test that.
PIP_ALLOWLIST = {
    ("tests.yml", "install-smoke"): {".", "pip"},
}

PINNED_REQ_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]*\])?==[A-Za-z0-9.+!_-]+$"
)


def _load_toml(path):
    with path.open("rb") as f:
        return tomllib.load(f)


def _jobs(text):
    """Map each job name under `jobs:` to its text."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if re.match(r"^jobs:\s*$", line))
    except StopIteration:
        return {}
    jobs, name, body = {}, None, []
    for line in lines[start + 1 :]:
        m = re.match(r"^  ([\w-]+):\s*(#.*)?$", line)
        if m:
            if name:
                jobs[name] = "\n".join(body)
            name, body = m.group(1), []
        elif name:
            body.append(line)
    if name:
        jobs[name] = "\n".join(body)
    return jobs


def _run_commands(job_text):
    """Yield each shell command in the job's `run:` steps.

    Joins backslash-continued lines and splits on `&&` and `;`.
    """
    lines = job_text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", lines[i])
        i += 1
        if not m:
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        if rest[:1] in ("|", ">"):
            block = []
            while i < len(lines) and (
                not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent
            ):
                block.append(lines[i].strip())
                i += 1
            script = "\n".join(block)
        else:
            script = rest
        script = re.sub(r"\s*\\\n\s*", " ", script)
        for line in script.splitlines():
            if line.lstrip().startswith("#"):
                continue
            for part in re.split(r"&&|;|\|\|", line):
                if part.strip():
                    yield part.strip()


def _pip_install_problems(command, allowed=frozenset()):
    """Return the arguments of a `pip install` command that are not pinned.

    Allowed: `name==version`, `-r FILE` together with `--require-hashes`, other
    flags, and the names in `allowed` (for an allowlisted job).
    """
    m = re.search(r"\bpip3?\s+install\b(.*)$", command)
    if not m:
        return []
    try:
        args = shlex.split(m.group(1))
    except ValueError:
        return [m.group(1).strip()]
    problems = []
    has_hashes = "--require-hashes" in args
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-r", "--requirement", "-c", "--constraint"):
            if not has_hashes:
                target = args[i + 1] if i + 1 < len(args) else ""
                problems.append(f"{arg} {target} without --require-hashes")
            i += 2
            continue
        if arg in ("-e", "--editable"):
            target = args[i + 1] if i + 1 < len(args) else ""
            problems.append(f"{arg} {target}")
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        if not (PINNED_REQ_RE.match(arg) or arg in allowed):
            problems.append(arg)
        i += 1
    return problems


# uv options that take a value, so the value is not read as the tool name.
UV_TOOL_VALUE_OPTIONS = {
    "--from",
    "--with",
    "--with-editable",
    "--with-requirements",
    "--python",
    "-p",
    "--index",
    "--default-index",
    "--index-url",
    "--extra-index-url",
    "-c",
    "--constraints",
    "--overrides",
    "--env-file",
    "--cache-dir",
    "--directory",
    "--project",
}
PINNED_TOOL_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]*\])?(==|@)[0-9][A-Za-z0-9.+!_-]*$"
)


def _tool_install_problems(command):
    """Return the tools a `uvx`, `uv tool` or `pipx` command takes unpinned.

    `uvx <tool>` and `uv tool run <tool>` need `<tool>@<version>` or a pinned
    `--from <name>==<version>`; `uv tool install` needs `<name>==<version>` (or
    `@<version>`); every `--with` must be pinned. `pipx install` is always
    reported: it resolves outside the lock.
    """
    m = re.search(r"\bpipx\s+install\b(.*)$", command)
    if m:
        return [f"pipx install{m.group(1)}".strip()]
    m = re.search(r"(?:\buvx|\buv\s+tool\s+(run|install))\b(.*)$", command)
    if not m:
        return []
    install = m.group(1) == "install"
    try:
        args = shlex.split(m.group(2))
    except ValueError:
        return [m.group(2).strip()]
    problems, positional, has_from = [], [], False
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, value = arg.partition("=")
        if arg in UV_TOOL_VALUE_OPTIONS or (eq and name in UV_TOOL_VALUE_OPTIONS):
            if not eq:
                name, value = arg, args[i + 1] if i + 1 < len(args) else ""
                i += 1
            if name in ("--from", "--with"):
                # The --from package names the tool; it is checked here once.
                has_from = has_from or name == "--from"
                if not PINNED_TOOL_RE.match(value):
                    problems.append(f"{name} {value}")
            i += 1
            continue
        if arg.startswith("-"):
            i += 1
            continue
        positional.append(arg)
        i += 1
    if not positional:
        return problems
    tool = positional[0]
    if install:
        if not PINNED_TOOL_RE.match(tool):
            problems.append(tool)
    elif not has_from and not PINNED_TOOL_RE.match(tool):
        problems.append(tool)
    return problems


def _workflow_files():
    return sorted(p for p in WORKFLOWS_DIR.iterdir() if p.suffix in (".yml", ".yaml"))


# The lockfile


def test_lockfile_present():
    assert LOCKFILE.is_file(), "uv.lock is missing; run `uv lock` and commit it"


def _lock_project():
    lock = _load_toml(LOCKFILE)
    name = _load_toml(PYPROJECT)["project"]["name"]
    projects = [p for p in lock.get("package", []) if p.get("name") == name]
    assert len(projects) == 1, f"uv.lock has {len(projects)} entries for {name}"
    return lock, projects[0]


def _spec_set(spec):
    return frozenset(s.strip().replace(" ", "") for s in spec.split(",") if s.strip())


def _parse_req(text):
    """Return (name, specifiers) of a plain `name<spec>` requirement."""
    m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*?)\s*$", text)
    assert (
        m and ";" not in text and "[" not in text
    ), f"unexpected requirement form: {text}"
    return m.group(1).lower().replace("_", "-"), _spec_set(m.group(2))


def _marker_set(marker):
    """Normalize `python_version >= '3.11'` the way uv writes it."""
    marker = re.sub(r"\bpython_version\b", "python_full_version", marker.strip())
    return marker.replace('"', "'")


def test_lock_matches_pyproject():
    """The lock was made from the current pyproject.toml.

    Runs without uv. `uv sync --locked` and `uv lock --check` in CI catch the
    same drift and more (for example a changed index).
    """
    assert LOCKFILE.is_file(), "uv.lock is missing"
    pyproject = _load_toml(PYPROJECT)
    project = pyproject["project"]
    lock, locked = _lock_project()

    assert lock.get("requires-python") == project["requires-python"]
    assert (
        locked.get("version") == project["version"]
    ), "uv.lock records another project version; run `uv lock` after a version bump"

    expected = set()
    for dep in project["dependencies"]:
        name, spec = _parse_req(dep)
        expected.add((name, spec, None))
    for extra, deps in project.get("optional-dependencies", {}).items():
        for dep in deps:
            name, spec = _parse_req(dep)
            expected.add((name, spec, extra))

    found = set()
    for req in locked["metadata"]["requires-dist"]:
        extra = None
        if "marker" in req:
            m = re.fullmatch(r"extra == '([\w-]+)'", req["marker"])
            assert m, f"unexpected marker in uv.lock: {req['marker']}"
            extra = m.group(1)
        found.add((req["name"], _spec_set(req.get("specifier", "")), extra))
    assert found == expected, (
        "uv.lock is stale; run `uv lock`. "
        f"Only in pyproject.toml: {sorted(expected - found, key=str)}; "
        f"only in uv.lock: {sorted(found - expected, key=str)}"
    )

    groups = pyproject.get("dependency-groups", {})
    locked_groups = locked["metadata"].get("requires-dev", {})
    assert set(locked_groups) == set(groups), "dependency groups differ; run `uv lock`"
    for group, deps in groups.items():
        want = set()
        for dep in deps:
            req, _, marker = dep.partition(";")
            want.add((*_parse_req(req), _marker_set(marker) if marker else None))
        have = {
            (r["name"], _spec_set(r.get("specifier", "")), r.get("marker"))
            for r in locked_groups[group]
        }
        assert have == want, f"dependency group {group} differs; run `uv lock`"


def _uv_version(uv):
    out = subprocess.run(
        [uv, "--version"], capture_output=True, text=True, timeout=30
    ).stdout
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(x) for x in m.groups()) if m else None


def test_uv_lock_check():
    """`uv lock --check` fails when uv.lock does not match pyproject.toml."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not on PATH; CI runs this check (tests.yml installs uv)")
    have = _uv_version(uv)
    want = tuple(int(x) for x in UV_VERSION.split("."))
    if have is None or have < want:
        pytest.skip(
            f"uv on PATH is older than {UV_VERSION}, the version that made "
            "uv.lock; CI runs this check"
        )
    result = subprocess.run(
        [uv, "lock", "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, f"uv lock --check failed:\n{result.stderr}"


# The workflows


@pytest.mark.parametrize(
    "command, allowed, problems",
    [
        (
            "pip install pytest pytest-asyncio",
            frozenset(),
            ["pytest", "pytest-asyncio"],
        ),
        ("python -m pip install --upgrade pip", frozenset(), ["pip"]),
        ('pip install -e ".[test]"', frozenset(), ["-e .[test]"]),
        ("pip install -e .", frozenset(), ["-e ."]),
        ("pip install safety>=2", frozenset(), ["safety>=2"]),
        ('python -m pip install "build==1.6.1" "twine==7.0.0"', frozenset(), []),
        (
            "pip install -r requirements.txt",
            frozenset(),
            ["-r requirements.txt without --require-hashes"],
        ),
        ("pip install --require-hashes -r req.txt", frozenset(), []),
        ("uv pip install foo", frozenset(), ["foo"]),
        ("/tmp/fresh/bin/pip install .", frozenset({".", "pip"}), []),
        ("/tmp/fresh/bin/pip install --upgrade pip", frozenset({".", "pip"}), []),
        ("uv sync --locked --extra test", frozenset(), []),
    ],
)
def test_pip_install_check_finds_unpinned_packages(command, allowed, problems):
    assert _pip_install_problems(command, allowed) == problems


@pytest.mark.parametrize(
    "command, problems",
    [
        ("uvx ruff check .", ["ruff"]),
        ("uvx ruff@0.9.1 check .", []),
        ("uvx --from pip-audit==2.10.1 pip-audit --locked .", []),
        ("uvx --from pip-audit pip-audit", ["--from pip-audit"]),
        ("uvx --from=uv==0.13.14 uv lock --check", []),
        ("uvx --python 3.12 black --check .", ["black"]),
        ("uvx --with requests black@24.1.0", ["--with requests"]),
        ("uv tool run bandit -r src", ["bandit"]),
        ("uv tool run bandit@1.9.4 -r src", []),
        ("uv tool install ruff", ["ruff"]),
        ("uv tool install ruff>=0.9", ["ruff>=0.9"]),
        ("uv tool install ruff==0.9.1", []),
        ("uv tool install --python 3.12 ruff==0.9.1", []),
        ("pipx install ruff", ["pipx install ruff"]),
        ("pipx install ruff==0.9.1", ["pipx install ruff==0.9.1"]),
        ("python -m pipx install black", ["pipx install black"]),
        ("uv sync --locked --extra test", []),
        ("uv run --no-sync pytest -m slow", []),
    ],
)
def test_tool_install_check_finds_unpinned_tools(command, problems):
    assert _tool_install_problems(command) == problems


def test_run_commands_join_continued_lines():
    job = (
        "    steps:\n"
        "      - name: x\n"
        "        run: |\n"
        "          python -m pip install \\\n"
        "            pytest\n"
        "          echo ok && pip install mock\n"
        "      - run: pip install a==1\n"
    )
    assert list(_run_commands(job)) == [
        "python -m pip install pytest",
        "echo ok",
        "pip install mock",
        "pip install a==1",
    ]


def test_no_unpinned_pip_install_in_workflows():
    """No workflow installs a package by a bare name or a version range.

    Covers `pip install`, `uvx`, `uv tool run`, `uv tool install` and
    `pipx install`. Test and audit tools come from uv.lock. The exceptions are in
    PIP_ALLOWLIST, each with its reason.
    """
    problems = []
    seen = 0
    for path in _workflow_files():
        for job, body in _jobs(path.read_text()).items():
            allowed = frozenset(PIP_ALLOWLIST.get((path.name, job), ()))
            for command in _run_commands(body):
                seen += 1
                bad_args = _pip_install_problems(command, allowed)
                bad_args += _tool_install_problems(command)
                for bad in bad_args:
                    problems.append(
                        f"{path.name} job {job}: `{command}` installs {bad!r}"
                    )
    assert seen > 20, "the workflow scan found too few run commands"
    assert not problems, "unpinned pip installs:\n" + "\n".join(problems)


def _workflow_job(workflow, job):
    jobs = _jobs((WORKFLOWS_DIR / workflow).read_text())
    assert job in jobs, f"{workflow} has no job {job}"
    return jobs[job]


def _uses_setup_uv(body):
    assert SETUP_UV_RE.search(body), "install uv with the pinned setup-uv action"
    assert re.search(
        rf'^\s*version:\s*"{re.escape(UV_VERSION)}"\s*$', body, re.M
    ), f'pin the uv version: `version: "{UV_VERSION}"`'


def test_ci_installs_from_the_lock():
    for workflow, jobs in LOCKED_JOBS.items():
        for job in jobs:
            body = _workflow_job(workflow, job)
            _uses_setup_uv(body)
            commands = list(_run_commands(body))
            assert any(
                c.startswith("uv sync --locked") for c in commands
            ), f"{workflow} job {job} does not run `uv sync --locked`"
            assert not any(
                re.search(r"\bpip3?\s+install\b", c) for c in commands
            ), f"{workflow} job {job} still installs with pip"
    build = _workflow_job("publish.yml", "build")
    _uses_setup_uv(build)
    assert "uv lock --check" in build, "publish.yml must refuse a stale uv.lock"
    text = RELEASING.read_text()
    assert UV_VERSION in text, f"RELEASING.md does not name uv {UV_VERSION}"
    for step in ("uv lock --upgrade-package", "uv lock --upgrade\n", "uv lock --check"):
        assert step in text, f"RELEASING.md does not explain `{step}`"


def test_security_audit_runs_pip_audit_on_the_lock():
    """pip-audit checks every locked version, for every Python version.

    The export is a pylock.toml file, which keeps each package's markers, and
    `pip-audit --locked` audits all of its entries. A requirements export
    would only be checked for the markers of the Python that runs pip-audit.
    """
    body = _workflow_job("regression_tests.yml", "security-audit")
    commands = list(_run_commands(body))
    assert any(
        c.startswith("uv export --frozen")
        and "--all-extras" in c
        and "--all-groups" in c
        and "--format pylock.toml" in c
        for c in commands
    ), "export the whole lock as pylock.toml"
    audit = [c for c in commands if "pip-audit" in c]
    assert audit, "security-audit does not run pip-audit"
    assert all("--locked" in c for c in audit)
    assert not re.search(
        r"pip-audit[^\n]*\|\|", body
    ), "a pip-audit finding must fail the job"
    assert "continue-on-error" not in body
    groups = _load_toml(PYPROJECT).get("dependency-groups", {})
    assert any(
        PIP_AUDIT_RE.match(d.split(";")[0].strip()) for d in groups.get("ci", [])
    ), "pin pip-audit with `==` in the `ci` dependency group"
    # safety is replaced by pip-audit (maintainer decision on #329): safety
    # pins filelock below 4.0, and every advisory fix for filelock is in 4.x.
    extras = _load_toml(PYPROJECT)["project"]["optional-dependencies"]
    assert not any(d.startswith("safety") for deps in extras.values() for d in deps)
    for path in _workflow_files():
        for job, job_text in _jobs(path.read_text()).items():
            for command in _run_commands(job_text):
                assert not re.match(
                    r"^(uv run (--no-sync )?)?safety\b", command
                ), f"{path.name} job {job}: {command}"


def test_dockerfile_installs_from_the_lock():
    text = DOCKERFILE.read_text()
    assert re.search(
        rf"\bfrom=ghcr\.io/astral-sh/uv:{re.escape(UV_VERSION)}@sha256:[0-9a-f]{{64}}\b",
        text,
    ), "take uv from the pinned image, by version and digest"
    assert re.search(
        r"^COPY\b.*\buv\.lock\b", text, re.M
    ), "the image build needs uv.lock"
    assert "uv export --frozen --no-dev" in text
    assert re.search(r"pip install\b[^\n]*--require-hashes[^\n]*-r\b", text)
    assert re.search(r"pip install\b[^\n]*--no-deps[^\n]*\s\.\s*$", text, re.M)
    assert not re.search(
        r"pip install --no-cache-dir \.\s*$", text, re.M
    ), "the dependency layer must not resolve the version ranges"


def test_dependabot_updates_the_lock():
    text = DEPENDABOT.read_text()
    m = re.search(r'(?ms)^  - package-ecosystem:\s*"uv"\s*$(.*?)(?=^  - |\Z)', text)
    assert m, "dependabot.yml has no uv entry"
    assert re.search(r'target-branch:\s*"development"', m.group(1))


def test_release_step_two_regenerates_the_lock():
    """A version bump changes the project version that uv.lock records.

    Until `uv lock` runs, `uv sync --locked`, `uv lock --check` and
    test_lock_matches_pyproject fail, so release step 2 must say to run it.
    """
    text = RELEASING.read_text()
    m = re.search(r"(?ms)^2\. \*\*Set the version.*?(?=^3\. )", text)
    assert m, "RELEASING.md has no step 2 (Set the version)"
    step = m.group(0)
    assert "uv lock" in step, "release step 2 does not say to run `uv lock`"
    assert UV_VERSION in step
    assert re.search(r"(?i)by hand", step), "say not to edit uv.lock by hand"


def test_every_uv_version_reference_agrees():
    """Every place that names the uv version names UV_VERSION.

    RELEASING.md lists these places for a move to another uv version.
    """
    patterns = [
        r"setup-uv@[0-9a-f]{40}[^\n]*\n\s*with:\n\s*version:\s*\"([\d.]+)\"",
        r"ghcr\.io/astral-sh/uv:([\d.]+)",
        r"\buv(?:==| )(\d+\.\d+\.\d+)\b",
        r"\[uv\]\([^)]*\) (\d+\.\d+\.\d+)",
        r'^UV_VERSION = "([\d.]+)"',
    ]
    found = {}
    for name in UV_VERSION_FILES:
        text = (REPO_ROOT / name).read_text()
        versions = set()
        for pattern in patterns:
            versions.update(re.findall(pattern, text, re.M))
        assert versions, f"{name} names no uv version; update UV_VERSION_FILES"
        found[name] = versions
    wrong = {n: v for n, v in found.items() if v != {UV_VERSION}}
    assert not wrong, f"uv versions other than {UV_VERSION}: {wrong}"
    releasing = RELEASING.read_text()
    for name in UV_VERSION_FILES:
        assert f"`{name}`" in releasing, f"RELEASING.md does not list {name}"
