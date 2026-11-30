"""Wall-clock tests stay out of the default run (issue #192).

Timing assertions depend on machine load, so tests that make them carry the
``performance`` marker and run only with ``--run-performance``.
"""

import ast
import re
from pathlib import Path

import pytest

from tests import conftest

TESTS_DIR = Path(__file__).parent
PERF_MODULE = TESTS_DIR / "test_performance_regression.py"
REPO_ROOT = TESTS_DIR.parent
REGRESSION_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "regression_tests.yml"
REGRESSION_RUNNER = REPO_ROOT / "run_regression_tests.py"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
README = REPO_ROOT / "README.md"
CLAUDE_DOC = REPO_ROOT / "CLAUDE.md"
PYPROJECT = REPO_ROOT / "pyproject.toml"
TESTING_DOC = REPO_ROOT / "TESTING.md"
CLOCK_CALLS = {
    "time",
    "time_ns",
    "perf_counter",
    "perf_counter_ns",
    "monotonic",
    "monotonic_ns",
    "process_time",
    "process_time_ns",
}
LOOP_GETTERS = {"get_event_loop", "get_running_loop"}


class _Config:
    def __init__(self, **options):
        self._options = {
            "--run-integration": False,
            "--run-performance": False,
            **options,
        }

    def getoption(self, name):
        return self._options[name]


class _Item:
    def __init__(self, *markers):
        self.keywords = {m: True for m in markers}
        self.added = []

    def add_marker(self, marker):
        self.added.append(marker)


def _skip_reasons(item):
    return [m.kwargs.get("reason") for m in item.added if m.name == "skip"]


def test_performance_tests_skipped_without_flag():
    perf, plain = _Item("performance"), _Item()
    conftest.pytest_collection_modifyitems(_Config(), [perf, plain])
    assert _skip_reasons(perf) == ["performance test: pass --run-performance"]
    assert plain.added == []


def test_performance_tests_run_with_flag():
    perf, integ = _Item("performance"), _Item("integration")
    conftest.pytest_collection_modifyitems(
        _Config(**{"--run-performance": True}), [perf, integ]
    )
    assert perf.added == []
    # The integration rule is independent of the performance flag.
    assert _skip_reasons(integ) == ["integration test: pass --run-integration"]


def test_integration_flag_does_not_enable_performance_tests():
    perf, integ = _Item("performance"), _Item("integration")
    conftest.pytest_collection_modifyitems(
        _Config(**{"--run-integration": True}), [perf, integ]
    )
    assert _skip_reasons(perf) == ["performance test: pass --run-performance"]
    assert integ.added == []


def _has_performance_marker(func):
    for dec in func.decorator_list:
        if (
            isinstance(dec, ast.Attribute)
            and dec.attr == "performance"
            and isinstance(dec.value, ast.Attribute)
            and dec.value.attr == "mark"
        ):
            return True
    return False


def _clock_names(tree):
    """Return (names bound to the time module, names bound to clock functions)."""
    modules, functions = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "time":
                    modules.add(alias.asname or "time")
        elif isinstance(node, ast.ImportFrom) and node.module == "time":
            for alias in node.names:
                if alias.name in CLOCK_CALLS:
                    functions.add(alias.asname or alias.name)
    return modules, functions


def _is_event_loop(node):
    """True for ``loop``-style names and ``asyncio.get_event_loop()`` calls."""
    if isinstance(node, ast.Name):
        return "loop" in node.id.lower()
    if isinstance(node, ast.Call):
        callee = node.func
        name = callee.attr if isinstance(callee, ast.Attribute) else getattr(
            callee, "id", None
        )
        return name in LOOP_GETTERS
    return False


def _reads_clock(func, modules=frozenset({"time"}), functions=frozenset()):
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        if isinstance(callee, ast.Name) and callee.id in functions:
            return True
        if not isinstance(callee, ast.Attribute):
            continue
        receiver = callee.value
        if (
            callee.attr in CLOCK_CALLS
            and isinstance(receiver, ast.Name)
            and receiver.id in modules
        ):
            return True
        if callee.attr == "time" and _is_event_loop(receiver):
            return True
    return False


def _test_functions(tree):
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)
        ) and node.name.startswith("test_"):
            yield node


def test_every_wall_clock_test_is_marked_performance():
    tree = ast.parse(PERF_MODULE.read_text())
    modules, functions = _clock_names(tree)
    timed = [
        f for f in _test_functions(tree) if _reads_clock(f, modules, functions)
    ]
    # Guard the check itself: the module has six wall-clock tests today.
    assert len(timed) >= 6
    unmarked = [f.name for f in timed if not _has_performance_marker(f)]
    assert unmarked == [], f"wall-clock tests without the performance marker: {unmarked}"


def test_performance_job_passes_run_performance():
    text = REGRESSION_WORKFLOW.read_text()
    runs = [
        line.strip()
        for line in text.splitlines()
        if "test_performance_regression.py" in line
    ]
    assert len(runs) == 1, runs
    for line in runs:
        assert "--run-performance" in line, line


def test_regression_runner_passes_run_performance():
    """The run_regression_tests.py command for the module passes the flag.

    Without it, every timing test is skipped and the runner reports success.
    """
    tree = ast.parse(REGRESSION_RUNNER.read_text())
    commands = [
        [e.value for e in node.elts if isinstance(e, ast.Constant)]
        for node in ast.walk(tree)
        if isinstance(node, ast.List)
        and any(
            isinstance(e, ast.Constant)
            and e.value == "tests/test_performance_regression.py"
            for e in node.elts
        )
    ]
    assert len(commands) == 1, commands
    for command in commands:
        assert "--run-performance" in command, command


def test_testing_doc_commands_pass_run_performance():
    commands = [
        line.strip()
        for line in TESTING_DOC.read_text().splitlines()
        if line.strip().startswith("pytest")
        and (
            "test_performance_regression.py" in line
            or "-m performance" in line
        )
    ]
    assert len(commands) >= 2, commands
    for line in commands:
        assert "--run-performance" in line, line


def _detects(source):
    tree = ast.parse(source)
    modules, functions = _clock_names(tree)
    (func,) = list(_test_functions(tree))
    return _reads_clock(func, modules, functions)


@pytest.mark.parametrize(
    "source",
    [
        "import time\ndef test_a():\n    time.time()\n",
        "import time\ndef test_a():\n    time.perf_counter()\n",
        "import time\ndef test_a():\n    time.monotonic()\n",
        "import time\ndef test_a():\n    time.process_time()\n",
        "import time\ndef test_a():\n    time.time_ns()\n",
        "import time\ndef test_a():\n    time.perf_counter_ns()\n",
        "import time\ndef test_a():\n    time.monotonic_ns()\n",
        "import time as t\ndef test_a():\n    t.monotonic()\n",
        "from time import perf_counter\ndef test_a():\n    perf_counter()\n",
        "from time import monotonic\ndef test_a():\n    monotonic()\n",
        "from time import time\ndef test_a():\n    time()\n",
        "from time import process_time\ndef test_a():\n    process_time()\n",
        "from time import perf_counter as pc\ndef test_a():\n    pc()\n",
        "async def test_a():\n    loop.time()\n",
        "async def test_a():\n    event_loop.time()\n",
        "import asyncio\ndef test_a():\n    asyncio.get_event_loop().time()\n",
        "import asyncio\nasync def test_a():\n    asyncio.get_running_loop().time()\n",
    ],
)
def test_clock_detector_finds_clock_reads(source):
    assert _detects(source)


@pytest.mark.parametrize(
    "source",
    [
        "import time\ndef test_a():\n    time.sleep(0)\n",
        "import asyncio\nasync def test_a():\n    await asyncio.sleep(0)\n",
        "from time import sleep\ndef test_a():\n    sleep(0)\n",
        "def test_a():\n    perf_counter()\n",
        "def test_a():\n    record.time()\n",
        "def test_a():\n    x = 1\n",
    ],
)
def test_clock_detector_ignores_non_clock_calls(source):
    assert not _detects(source)


def _markers_used_by_tests():
    """Marker names that at least one test module applies."""
    used = set()
    for path in TESTS_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "mark"
            ):
                used.add(node.attr)
    return used


def _marker_names(expression):
    return set(re.findall(r"[A-Za-z_]\w*", expression)) - {"and", "or", "not"}


def _workflow_files(directory):
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


def _text_markers(text):
    """Marker names in the pytest -m expressions of a shell or YAML text.

    Joins backslash-continued lines first, so a -m on a continuation line
    of a pytest command is read too.
    """
    names = set()
    for line in re.sub(r"\\\n", " ", text).splitlines():
        if "pytest" not in line:
            continue
        for match in re.finditer(r"""-m\s+(?:"([^"]*)"|'([^']*)'|(\S+))""", line):
            expr = next(g for g in match.groups() if g is not None)
            # Skip "python -m pytest": that -m names a module.
            if expr != "pytest":
                names |= _marker_names(expr)
    return names


def _registered_markers():
    """Marker names registered in pyproject.toml (pytest ini_options)."""
    text = PYPROJECT.read_text()
    block = text[text.index("markers = [") :]
    block = block[: block.index("]")]
    return set(re.findall(r'^\s*"(\w+):', block, re.MULTILINE))


def _selected_markers():
    """Marker names in the -m expressions of CI, the runner and the docs."""
    found = {}
    docs = [TESTING_DOC, README, CLAUDE_DOC]
    for path in [*_workflow_files(WORKFLOWS_DIR), *docs]:
        names = _text_markers(path.read_text())
        if names:
            found.setdefault(path.name, set()).update(names)
    for node in ast.walk(ast.parse(REGRESSION_RUNNER.read_text())):
        if not isinstance(node, ast.List):
            continue
        items = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
        for flag, expr in zip(items, items[1:]):
            # Skip "python -m pytest": that -m names a module, not markers.
            if flag == "-m" and isinstance(expr, str) and expr != "pytest":
                found.setdefault(REGRESSION_RUNNER.name, set()).update(
                    _marker_names(expr)
                )
    return found


def test_ci_selects_only_markers_that_tests_use():
    """No CI step, runner command or documented example (TESTING.md,
    README.md, CLAUDE.md) selects a marker that no test carries.

    Such a command selects no tests, or all of them, and still passes (#256
    removed the only ``slow`` test together with the step that ran it, and
    the ``pytest -m security`` example, which selected no tests).
    """
    used = _markers_used_by_tests()
    selected = _selected_markers()
    # Guard the check itself: the workflows select docker today, and
    # TESTING.md documents -m integration.
    assert "docker" in set().union(*selected.values()), selected
    assert "integration" in selected.get(TESTING_DOC.name, set()), selected
    unused = {
        name: sorted(markers - used)
        for name, markers in selected.items()
        if markers - used
    }
    assert unused == {}, f"-m selects markers no test uses: {unused}"


@pytest.mark.parametrize(
    "expression, names",
    [
        ("slow", {"slow"}),
        ("not slow", {"slow"}),
        ("integration and not docker", {"integration", "docker"}),
    ],
)
def test_marker_names_parses_expressions(expression, names):
    assert _marker_names(expression) == names


def test_no_test_carries_the_slow_marker():
    """#256 removed the only slow test, so the marker is unregistered."""
    used = _markers_used_by_tests()
    assert "performance" in used
    assert "slow" not in used


@pytest.mark.parametrize(
    "text, names",
    [
        ('run: pytest -m "not docker"\n', {"docker"}),
        (
            'run: |\n  pytest tests/x.py -v \\\n    -m "slow" --run-performance\n',
            {"slow"},
        ),
        ("pytest tests/x.py \\\n  --tb=short \\\n  -m slow\n", {"slow"}),
        ("python -m pytest tests/x.py\n", set()),
        ("python -m pip install -e .\n", set()),
    ],
)
def test_text_markers_reads_continued_lines(text, names):
    assert _text_markers(text) == names


def test_workflow_files_include_yml_and_yaml(tmp_path):
    for name in ("a.yml", "b.yaml", "c.txt"):
        (tmp_path / name).write_text("")
    assert [p.name for p in _workflow_files(tmp_path)] == ["a.yml", "b.yaml"]


def test_docs_are_scanned_for_marker_selections():
    selected = _selected_markers()
    for doc in (README, CLAUDE_DOC):
        assert "docker" in selected.get(doc.name, set()), selected


def test_registered_markers_are_used_by_tests():
    """Every registered marker is carried by a test or selected by a command.

    A registered marker that no test carries and no command selects is dead
    weight: selecting it runs nothing (#256).
    """
    registered = _registered_markers()
    assert {"performance", "integration", "docker"} <= registered
    selected = set().union(*_selected_markers().values())
    unused = sorted(registered - _markers_used_by_tests() - selected)
    assert unused == [], f"registered markers nothing uses: {unused}"
    for name in ("security", "slow", "regression", "blockchain"):
        assert name not in registered
