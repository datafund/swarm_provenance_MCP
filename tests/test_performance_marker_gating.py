"""Wall-clock tests stay out of the default run (issue #192).

Timing assertions depend on machine load, so tests that make them carry the
``performance`` marker and run only with ``--run-performance``.
"""

import ast
import re
import shlex
import sys

if sys.version_info >= (3, 11):
    import tomllib
else:  # pytest depends on tomli before Python 3.11
    import tomli as tomllib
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


def _markers_in_source(source):
    """Marker names applied as ``pytest.mark.<name>`` in a module.

    Also counts ``pt.mark.<name>`` after ``import pytest as pt`` and
    ``mark.<name>`` after ``from pytest import mark``. Any other
    ``<x>.mark.<name>`` is not a pytest marker.
    """
    tree = ast.parse(source)
    pytest_names, mark_names = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pytest":
                    pytest_names.add(alias.asname or "pytest")
        elif isinstance(node, ast.ImportFrom) and node.module == "pytest":
            for alias in node.names:
                if alias.name == "mark":
                    mark_names.add(alias.asname or "mark")
    used = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        base = node.value
        if (
            isinstance(base, ast.Attribute)
            and base.attr == "mark"
            and isinstance(base.value, ast.Name)
            and base.value.id in pytest_names
        ) or (isinstance(base, ast.Name) and base.id in mark_names):
            used.add(node.attr)
    return used


def _markers_used_by_tests():
    """Marker names that at least one test module applies."""
    used = set()
    for path in TESTS_DIR.rglob("*.py"):
        used |= _markers_in_source(path.read_text())
    return used


def _marker_names(expression):
    return set(re.findall(r"[A-Za-z_]\w*", expression)) - {"and", "or", "not"}


def _workflow_files(directory):
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


# -m followed by a marker expression: "-m expr", "-mexpr", "-m=expr".
M_OPTION = re.compile(r"""(?<![\w-])-m\s*=?\s*(?:"([^"]*)"|'([^']*)'|(\S+))""")
# A Python interpreter: "python", "python3", "python3.11", "/usr/bin/python3".
PYTHON = re.compile(r"(?:^|[\s/])python[\d.]*$")


def _option_markers(text):
    names = set()
    for match in M_OPTION.finditer(text):
        # Skip "python -m <module>": that -m names a module, not markers.
        if PYTHON.search(text[: match.start()].rstrip()):
            continue
        expr = next(g for g in match.groups() if g is not None)
        if expr != "pytest":
            names |= _marker_names(expr)
    return names


def _args_markers(args):
    """Marker names in the -m options of an argument list.

    Reads "-m", "<expr>" pairs and single "-m<expr>" or "-m=<expr>"
    arguments. Skips the -m of "python -m <module>". An argument that is
    not a string literal is None; a -m after it is taken as
    "sys.executable -m <module>".
    """
    names = set()
    for i, arg in enumerate(args):
        if not isinstance(arg, str) or not arg.startswith("-m"):
            continue
        if arg != "-m":
            names |= _marker_names(arg[2:].lstrip("="))
            continue
        prev = args[i - 1] if i else ""
        if prev is None or PYTHON.search(prev):
            continue
        following = args[i + 1] if i + 1 < len(args) else None
        if isinstance(following, str):
            names |= _marker_names(following)
    return names


def _text_markers(text):
    """Marker names in the pytest -m expressions of a shell or YAML text.

    Joins backslash-continued lines first, so a -m on a continuation line
    of a pytest command is read too.
    """
    names = set()
    for line in re.sub(r"\\\n", " ", text).splitlines():
        # A commented-out command neither trips nor satisfies the guard.
        if line.lstrip().startswith("#"):
            continue
        if "pytest" in line:
            names |= _option_markers(line)
    return names


def _pytest_options(text):
    return tomllib.loads(text).get("tool", {}).get("pytest", {}).get(
        "ini_options", {}
    )


def _addopts_markers(text):
    """Marker names in the -m expressions of pyproject.toml addopts."""
    addopts = _pytest_options(text).get("addopts", "")
    if isinstance(addopts, str):
        addopts = shlex.split(addopts)
    return _args_markers(addopts)


def _registered_markers(text=None):
    """Marker names registered in pyproject.toml (pytest ini_options)."""
    if text is None:
        text = PYPROJECT.read_text()
    markers = _pytest_options(text).get("markers", [])
    return {m.split(":", 1)[0].strip() for m in markers}


def _selected_markers():
    """Marker names in the -m expressions of CI, the runner and the docs."""
    found = {}
    docs = [TESTING_DOC, README, CLAUDE_DOC]
    for path in [*_workflow_files(WORKFLOWS_DIR), *docs]:
        names = _text_markers(path.read_text())
        if names:
            found.setdefault(path.name, set()).update(names)
    names = _addopts_markers(PYPROJECT.read_text())
    if names:
        found.setdefault(PYPROJECT.name, set()).update(names)
    for node in ast.walk(ast.parse(REGRESSION_RUNNER.read_text())):
        if not isinstance(node, ast.List):
            continue
        items = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
        names = _args_markers(items)
        if names:
            found.setdefault(REGRESSION_RUNNER.name, set()).update(names)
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
        ("pytest -mslow\n", {"slow"}),
        ("pytest -m=slow\n", {"slow"}),
        ('pytest -m="not slow"\n', {"slow"}),
        ("pytest -m = slow\n", {"slow"}),
        ("pytest --run-mslow\n", set()),
        ("python -m pip install pytest\n", set()),
        ("python3 -m pip install pytest\n", set()),
        ("python3.11 -m pytest tests/x.py\n", set()),
        ("python3 -m pytest tests/x.py -m slow\n", {"slow"}),
        ("# pytest -m slow\n", set()),
        ("  #  run: pytest -m slow\n", set()),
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

    A registered marker that no test carries and no command selects has no
    use: selecting it runs nothing (#256).
    """
    registered = _registered_markers()
    assert {"performance", "integration", "docker"} <= registered
    selected = set().union(*_selected_markers().values())
    unused = sorted(registered - _markers_used_by_tests() - selected)
    assert unused == [], f"registered markers nothing uses: {unused}"
    for name in ("security", "slow", "regression", "blockchain"):
        assert name not in registered


@pytest.mark.parametrize(
    "text, names",
    [
        ('[tool.pytest.ini_options]\naddopts = "-v -m \'not slow\'"\n', {"slow"}),
        ('[tool.pytest.ini_options]\naddopts = ["-v", "-mslow"]\n', {"slow"}),
        ('[tool.pytest.ini_options]\naddopts = ["-m=not slow"]\n', {"slow"}),
        ('[tool.pytest.ini_options]\naddopts = ["-m", "not slow"]\n', {"slow"}),
        ('[tool.pytest.ini_options]\naddopts = "-v --tb=short"\n', set()),
        ("[tool.other]\nx = 1\n", set()),
    ],
)
def test_addopts_markers(text, names):
    assert _addopts_markers(text) == names


def test_registered_markers_survive_a_bracket_in_a_description():
    text = (
        "[tool.pytest.ini_options]\n"
        "markers = [\n"
        '    "alpha: uses [brackets] in its text",\n'
        '    "beta: second",\n'
        "]\n"
    )
    assert _registered_markers(text) == {"alpha", "beta"}


@pytest.mark.parametrize(
    "source, names",
    [
        ("import pytest\n@pytest.mark.alpha\ndef test_a(): pass\n", {"alpha"}),
        ("import pytest as pt\n@pt.mark.alpha\ndef test_a(): pass\n", {"alpha"}),
        ("from pytest import mark\n@mark.alpha\ndef test_a(): pass\n", {"alpha"}),
        (
            "from pytest import mark as m\n@m.alpha\ndef test_a(): pass\n",
            {"alpha"},
        ),
        ("import pytest\npytestmark = pytest.mark.alpha\n", {"alpha"}),
        ("x = record.mark.alpha\n", set()),
        ("import pytest\nx = other.mark.alpha\n", set()),
        ("mark = object()\nx = mark.alpha\n", set()),
    ],
)
def test_markers_in_source_counts_only_pytest_marks(source, names):
    assert _markers_in_source(source) == names



@pytest.mark.parametrize(
    "args, names",
    [
        (["python", "-m", "pytest", "tests/x.py", "-m", "slow"], {"slow"}),
        (["python", "-m", "pytest", "-mslow"], {"slow"}),
        (["python", "-m", "pytest", "-m=not slow"], {"slow"}),
        (["python3", "-m", "pytest", "tests/x.py"], set()),
        (["python", "-m", "pip", "install", "pytest"], set()),
        ([None, "-m", "pytest", "-m", "docker"], {"docker"}),
        (["pytest", "tests/x.py", "--run-performance"], set()),
    ],
)
def test_args_markers_reads_every_m_form(args, names):
    assert _args_markers(args) == names
