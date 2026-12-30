"""集成测试不允许跳过。"""

import pytest

_skipped: list[str] = []


def _is_integration(nodeid: str) -> bool:
    return "integration" in nodeid.replace("\\", "/").split("::")[0].split("/")


def pytest_collectreport(report: pytest.CollectReport) -> None:
    if report.skipped and _is_integration(report.nodeid):
        _skipped.append(report.nodeid)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.skipped and _is_integration(report.nodeid):
        _skipped.append(report.nodeid)


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if _skipped:
        terminalreporter.write_line("集成测试不允许跳过：" + "、".join(_skipped), red=True)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if _skipped:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
