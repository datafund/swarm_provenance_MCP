"""No test path, script or test-run setting reaches the production gateway by
default (#280).

None of these tests sends a request to a real gateway. The subprocess tests
point HTTP_PROXY and HTTPS_PROXY at a closed local port, so a request that slips
through fails on this machine.
"""

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PRODUCTION_HOST = "provenance-gateway.datafund.io"
PRODUCTION_URL = f"https://{PRODUCTION_HOST}"
USER_TESTS_SCRIPT = REPO_ROOT / "user-tests" / "test_full_provenance_workflow.py"
CLOSED_PORT = "http://127.0.0.1:9"


def _offline_env(**overrides):
    """Environment for a subprocess that must not reach any real host."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("SWARM_", "CHAIN_", "PROVENANCE_"))
    }
    env.update(
        HTTP_PROXY=CLOSED_PORT,
        HTTPS_PROXY=CLOSED_PORT,
        http_proxy=CLOSED_PORT,
        https_proxy=CLOSED_PORT,
        NO_PROXY="",
        no_proxy="",
    )
    env.update(overrides)
    return env


# --- The test fixtures and scripts in the repository -------------------------


def _python_files():
    files = sorted((REPO_ROOT / "tests").glob("*.py"))
    files += sorted((REPO_ROOT / "user-tests").glob("*.py"))
    files += sorted((REPO_ROOT / "scripts").glob("*.py"))
    files.append(REPO_ROOT / "run_regression_tests.py")
    return files


def _is_main_guard(node):
    test = node.test if isinstance(node, ast.If) else None
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and any(
            isinstance(c, ast.Constant) and c.value == "__main__"
            for c in test.comparators
        )
    )


def _call_name(call):
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _names_production(node):
    return isinstance(node, ast.Constant) and (
        isinstance(node.value, str) and PRODUCTION_HOST in node.value.lower()
    )


@pytest.mark.parametrize(
    "path", _python_files(), ids=lambda p: str(p.relative_to(REPO_ROOT))
)
def test_no_main_block_buys_a_stamp(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for block in (n for n in ast.walk(tree) if _is_main_guard(n)):
        for node in ast.walk(block):
            if isinstance(node, ast.Call):
                assert _call_name(node) != "purchase_stamp", (
                    f"{path.name}:{node.lineno} buys a stamp when run as a script"
                )


# Calls whose arguments pick a gateway, or a fallback value for one.
_GATEWAY_CHOOSERS = {"get", "getenv", "SwarmGatewayClient", "StampWorkflowTester"}


@pytest.mark.parametrize(
    "path", _python_files(), ids=lambda p: str(p.relative_to(REPO_ROOT))
)
def test_no_production_gateway_fallback(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) in _GATEWAY_CHOOSERS:
            values = list(node.args) + [k.value for k in node.keywords]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            values = node.args.defaults + [
                d for d in node.args.kw_defaults if d is not None
            ]
        else:
            continue
        for value in values:
            assert not _names_production(value), (
                f"{path.name}:{value.lineno} falls back to the production gateway"
            )


def test_end_to_end_fixture_uses_the_test_gateway(monkeypatch):
    """With SWARM_GATEWAY_URL unset, the fixture still uses the URL the test
    run forced into the settings, not a production fallback."""
    from swarm_provenance_mcp.config import settings
    from tests import conftest
    from tests import test_end_to_end_workflow as e2e

    conftest.skip_if_production_run()

    monkeypatch.delenv("SWARM_GATEWAY_URL", raising=False)
    gen = e2e.workflow_tester.__wrapped__()
    tester = next(gen)
    try:
        assert PRODUCTION_HOST not in tester.gateway_url
        assert tester.gateway_url == settings.swarm_gateway_url
    finally:
        gen.close()


def test_integration_module_uses_the_test_gateway():
    from swarm_provenance_mcp.config import settings
    from tests import conftest, test_integration

    conftest.skip_if_production_run()

    assert test_integration.GATEWAY_URL == settings.swarm_gateway_url
    assert PRODUCTION_HOST not in test_integration.GATEWAY_URL


# --- Which URLs count as production ------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        PRODUCTION_URL,
        PRODUCTION_URL + "/",
        "https://PROVENANCE-GATEWAY.DATAFUND.IO",
        "https://provenance-gateway.datafund.io.",
        "https://provenance-gateway.datafund.io.:443/api",
        "http://user:pw@provenance-gateway.datafund.io",
        "  https://provenance-gateway.datafund.io  ",
        # No scheme: urllib3 still reads the host, so this fails closed.
        "provenance-gateway.datafund.io",
        # urlsplit reads host "x" here, but requests sends it to production.
        "https://provenance-gateway.datafund.io\\@x/p",
        "https://gw.example\\@provenance-gateway.datafund.io",
    ],
)
def test_production_spellings_are_recognised(url):
    from tests.gateway_guard import is_production_gateway

    assert is_production_gateway(url)


@pytest.mark.parametrize(
    "url",
    [
        CLOSED_PORT,
        "http://localhost:8000",
        "https://gw.example",
        "https://provenance-gateway.datafund.io.example",
        "",
        "http://[::1",
    ],
)
def test_other_urls_are_not_production(url):
    from tests.gateway_guard import is_production_gateway

    assert not is_production_gateway(url)


@pytest.mark.parametrize(
    "value, allowed", [("1", True), (" 1 ", True), ("", False), ("0", False),
                       ("true", False), (None, False)]
)
def test_production_opt_in_is_1_ignoring_spaces(value, allowed):
    from tests.gateway_guard import ALLOW_PRODUCTION_ENV, production_allowed

    environ = {} if value is None else {ALLOW_PRODUCTION_ENV: value}
    assert production_allowed(environ) is allowed


def test_refusal_names_the_opt_in_but_not_the_url():
    from tests.gateway_guard import ALLOW_PRODUCTION_ENV, production_refusal

    url = "https://user:secret@provenance-gateway.datafund.io"
    message = production_refusal("SWARM_TEST_GATEWAY_URL", url, {})
    assert ALLOW_PRODUCTION_ENV in message
    assert "secret" not in message
    assert production_refusal("X", url, {ALLOW_PRODUCTION_ENV: "1"}) is None
    assert production_refusal("X", CLOSED_PORT, {}) is None


def test_refusal_says_the_opt_in_is_read_from_the_environment():
    from tests.gateway_guard import production_refusal

    message = production_refusal("X", PRODUCTION_URL, {})
    assert "in the environment, not in the env file" in message


@pytest.mark.parametrize(
    "path",
    [
        REPO_ROOT / "user-tests" / "README.md",
        USER_TESTS_SCRIPT,
        REPO_ROOT / "TESTING.md",
        REPO_ROOT / "CLAUDE.md",
    ],
    ids=lambda p: p.name,
)
def test_docs_say_the_opt_in_is_environment_only(path):
    text = path.read_text(encoding="utf-8")
    assert "SWARM_TEST_ALLOW_PRODUCTION=1" in text
    assert "in the environment, not in the env file" in text
    assert "exactly 1" not in text


@pytest.mark.parametrize(
    "path", [REPO_ROOT / "user-tests" / "README.md", USER_TESTS_SCRIPT],
    ids=lambda p: p.name,
)
def test_user_tests_docs_show_a_command_that_works(path):
    text = path.read_text(encoding="utf-8")
    assert "python -m user-tests" not in text
    assert "python user-tests/test_full_provenance_workflow.py" in text


# --- The test run fails closed -----------------------------------------------


def _collect(env):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_config_loading.py",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_test_run_refuses_production_without_opt_in():
    proc = _collect(_offline_env(SWARM_TEST_GATEWAY_URL=PRODUCTION_URL))
    output = proc.stdout + proc.stderr
    assert proc.returncode == pytest.ExitCode.USAGE_ERROR, output
    assert "SWARM_TEST_ALLOW_PRODUCTION=1" in output


def test_test_run_accepts_production_with_opt_in():
    proc = _collect(
        _offline_env(
            SWARM_TEST_GATEWAY_URL=PRODUCTION_URL, SWARM_TEST_ALLOW_PRODUCTION="1"
        )
    )
    assert proc.returncode == pytest.ExitCode.OK, proc.stdout + proc.stderr


def test_production_stays_blocked_in_a_normal_run(blocked_production_requests):
    """Requests to production are allowed only when SWARM_TEST_GATEWAY_URL
    names it and the opt-in is set."""
    import requests

    from tests import conftest

    conftest.skip_if_production_run()
    assert not conftest.PRODUCTION_REQUESTS_ALLOWED
    with pytest.raises(RuntimeError, match="production gateway"):
        requests.get(f"{PRODUCTION_URL}./", timeout=1)
    assert blocked_production_requests == [f"GET {PRODUCTION_URL}./"]
    blocked_production_requests.clear()


def test_blocked_request_report_hides_userinfo_and_query(
    blocked_production_requests,
):
    import requests

    from tests import conftest

    conftest.skip_if_production_run()
    url = "https://user:secret@provenance-gateway.datafund.io/a/b?token=q#f"
    with pytest.raises(RuntimeError, match="production gateway") as excinfo:
        requests.get(url, timeout=1)
    expected = f"GET {PRODUCTION_URL}/a/b"
    assert blocked_production_requests == [expected]
    blocked_production_requests.clear()
    message = str(excinfo.value)
    assert expected in message
    for secret in ("user", "secret", "token", "?", "#"):
        assert secret not in message


# --- The live UX audit in user-tests/ ----------------------------------------


def _load_user_tests_module():
    spec = importlib.util.spec_from_file_location(
        "user_tests_full_workflow_280", USER_TESTS_SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "url, explicit, environ, refused",
    [
        (PRODUCTION_URL, False, {}, True),
        (CLOSED_PORT, False, {}, True),
        (PRODUCTION_URL, True, {}, True),
        (PRODUCTION_URL, True, {"SWARM_TEST_ALLOW_PRODUCTION": "1"}, False),
        ("http://localhost:8000", True, {}, False),
    ],
)
def test_user_tests_gateway_choice(url, explicit, environ, refused):
    module = _load_user_tests_module()
    message = module.gateway_choice_refusal(url, explicit, environ)
    assert (message is not None) is refused
    if refused:
        assert "SWARM_GATEWAY_URL" in message


@pytest.mark.parametrize("gateway", [None, PRODUCTION_URL])
def test_user_tests_script_refuses_before_any_request(tmp_path, gateway):
    # Never start the script unless it has the check, so this test cannot run
    # the live audit.
    assert hasattr(_load_user_tests_module(), "gateway_choice_refusal")
    overrides = {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)}
    if gateway:
        overrides["SWARM_GATEWAY_URL"] = gateway
    proc = subprocess.run(
        [sys.executable, str(USER_TESTS_SCRIPT)],
        cwd=REPO_ROOT,
        env=_offline_env(**overrides),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0
    assert "SWARM_GATEWAY_URL" in proc.stderr
    assert "Health Check" not in proc.stdout


def test_guard_docstring_matches_the_opt_in_rule():
    from tests import gateway_guard

    doc = gateway_guard.production_allowed.__doc__
    assert "exactly" not in doc
    assert "ignoring surrounding spaces" in doc


def test_user_tests_script_refuses_before_loading_the_server(tmp_path):
    """With CHAIN_ENABLED=true, the refusal comes before the server module is
    imported, so no chain RPC connection is attempted either."""
    assert hasattr(_load_user_tests_module(), "gateway_choice_refusal")
    proc = subprocess.run(
        [sys.executable, "-X", "importtime", str(USER_TESTS_SCRIPT)],
        cwd=REPO_ROOT,
        env=_offline_env(
            HOME=str(tmp_path),
            XDG_CONFIG_HOME=str(tmp_path),
            CHAIN_ENABLED="true",
            CHAIN_RPC_URL=CLOSED_PORT,
        ),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 1
    timing = [ln for ln in proc.stderr.splitlines() if ln.startswith("import time:")]
    other = [ln for ln in proc.stderr.splitlines() if ln not in timing]
    assert other and other[-1].startswith("Set SWARM_GATEWAY_URL"), other
    imported = {line.rsplit("|", 1)[-1].strip() for line in timing}
    assert "swarm_provenance_mcp.config" in imported
    assert "swarm_provenance_mcp.server" not in imported
    assert "swarm_provenance_mcp.chain" not in imported
    assert not any("127.0.0.1" in ln or "RPC" in ln for ln in other), other


# --- Review round 2 ----------------------------------------------------------


_PRODUCTION_REQUEST_TESTS = [
    (
        "tests.test_install_and_release_safety",
        "TestTestsStayOffProduction.test_default_gateway_url_is_not_production",
        False,
    ),
    (
        "tests.test_install_and_release_safety",
        "TestTestsStayOffProduction.test_requests_to_production_gateway_are_blocked",
        True,
    ),
    (
        "tests.test_production_gateway_defaults_280",
        "test_production_stays_blocked_in_a_normal_run",
        True,
    ),
    (
        "tests.test_production_gateway_defaults_280",
        "test_blocked_request_report_hides_userinfo_and_query",
        True,
    ),
    (
        "tests.test_production_gateway_defaults_280",
        "test_end_to_end_fixture_uses_the_test_gateway",
        "monkeypatch",
    ),
    (
        "tests.test_production_gateway_defaults_280",
        "test_integration_module_uses_the_test_gateway",
        False,
    ),
]


@pytest.mark.parametrize(
    "module_name, qualname, takes_blocked_list",
    _PRODUCTION_REQUEST_TESTS,
    ids=[q.rsplit(".", 1)[-1] for _, q, _ in _PRODUCTION_REQUEST_TESTS],
)
def test_guard_tests_skip_in_an_opted_in_run(
    monkeypatch, module_name, qualname, takes_blocked_list
):
    """In a run that may reach production on purpose, the tests that check
    the guard skip instead of failing or sending a real request."""
    import importlib

    import requests.adapters

    from tests import conftest

    sent = []

    def fake_send(self, request, *args, **kwargs):
        sent.append(request.url)
        raise RuntimeError("fake adapter: no network")

    # Replace the transport too, so nothing can leave this machine even
    # though the simulated opt-in turns the guard off.
    fake_send.blocks_production_gateway = True
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fake_send)
    monkeypatch.setattr(conftest, "PRODUCTION_REQUESTS_ALLOWED", True)

    target = importlib.import_module(module_name)
    owner, _, name = qualname.rpartition(".")
    test = getattr(getattr(target, owner)() if owner else target, name)
    with pytest.raises(pytest.skip.Exception):
        if takes_blocked_list == "monkeypatch":
            test(monkeypatch)
        elif takes_blocked_list:
            test([])
        else:
            test()
    assert sent == []


def test_backslash_refusal_says_the_url_may_be_invalid():
    from tests.gateway_guard import production_refusal

    message = production_refusal("X", "https://gw.example\\@other.example", {})
    assert "names the production gateway or is not a valid URL" in message
    plain = production_refusal("X", PRODUCTION_URL, {})
    assert "names the production gateway." in plain
    assert "not a valid URL" not in plain


@pytest.mark.parametrize(
    "url, label",
    [
        ("https://u:p@h.example:8443/a/b;s=1?q=2#f", "https://h.example/a/b"),
        ("https://h.example/a;jsessionid=x", "https://h.example/a"),
        ("http://h.example", "http://h.example"),
        ("http://u:p@[::1]:8000/a?q=1", "http://[::1]/a"),
        ("https://[2001:db8::1]/", "https://[2001:db8::1]/"),
    ],
)
def test_url_label_keeps_scheme_host_and_path_only(url, label):
    from tests.gateway_guard import url_label

    assert url_label(url) == label


def test_user_tests_report_hides_gateway_userinfo(tmp_path, monkeypatch):
    import shutil

    from swarm_provenance_mcp.config import settings

    copy = tmp_path / "audit.py"
    shutil.copy(USER_TESTS_SCRIPT, copy)
    spec = importlib.util.spec_from_file_location("user_tests_report_280", copy)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        settings, "swarm_gateway_url", "http://user:secret@127.0.0.1:9/gw?k=v"
    )
    module.write_report([])
    report = (tmp_path / "UX_AUDIT_REPORT.md").read_text()
    assert "**Gateway:** http://127.0.0.1:9/gw" in report
    assert "secret" not in report and "k=v" not in report


def test_user_tests_banner_hides_gateway_userinfo(tmp_path):
    """The audit's start-up banner. The gateway is a closed local port, so the
    health check fails and the audit stops before it writes its report."""
    assert hasattr(_load_user_tests_module(), "gateway_choice_refusal")
    proc = subprocess.run(
        [sys.executable, str(USER_TESTS_SCRIPT)],
        cwd=REPO_ROOT,
        env=_offline_env(
            HOME=str(tmp_path),
            XDG_CONFIG_HOME=str(tmp_path),
            SWARM_GATEWAY_URL="http://user:secret@127.0.0.1:9",
        ),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert "Gateway:  http://127.0.0.1:9" in proc.stdout, proc.stdout
    assert "secret" not in proc.stdout + proc.stderr


def test_testing_md_says_the_guard_is_off_in_an_opted_in_run():
    text = (REPO_ROOT / "TESTING.md").read_text(encoding="utf-8")
    assert "## The test run never touches the production gateway" not in text
    assert "## By default, the test run never touches the production gateway" in text
    assert "turns the guard off for the whole selected test run" in text
    assert (
        "SWARM_TEST_ALLOW_PRODUCTION=1 pytest -m integration --run-integration"
        in text
    )


def test_conftest_docstring_qualifies_the_guard():
    from tests import conftest

    doc = " ".join(conftest.__doc__.split())
    assert "unless SWARM_TEST_ALLOW_PRODUCTION=1 is set" in doc.replace("``", "")


def _docker_run_lists(tree):
    """``docker run`` command lists, with the function that holds each."""
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef):
            continue
        for node in ast.walk(func):
            if not isinstance(node, ast.List) or len(node.elts) < 2:
                continue
            head = [e.value for e in node.elts[:2] if isinstance(e, ast.Constant)]
            if head == ["docker", "run"]:
                yield func.name, node


def test_docker_tests_never_start_the_image_with_the_default_gateway():
    """Every container a test starts gets an explicit SWARM_GATEWAY_URL,
    unless it overrides the entrypoint and so never starts the server.
    send_mcp_messages adds the closed port to its command in a loop."""
    path = REPO_ROOT / "tests" / "test_docker.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = list(_docker_run_lists(tree))
    assert found
    for func_name, node in found:
        source = ast.unparse(node)
        if func_name == "send_mcp_messages" or "--entrypoint" in source:
            continue
        assert "SWARM_GATEWAY_URL" in source, f"{func_name}:{node.lineno}"
