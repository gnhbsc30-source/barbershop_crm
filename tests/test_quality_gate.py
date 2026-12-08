from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from scripts.quality_gate import LAUNCHER, validate_report


def report(tmp_path, inner, *, source=LAUNCHER[0], name=LAUNCHER[1]):
    path = tmp_path / "report.xml"
    path.write_text(
        f'<testsuites><testsuite><testcase file="{source}" name="{name}">'
        f'{inner}</testcase></testsuite></testsuites>', encoding="utf-8")
    return path


def test_quality_gate_accepts_launcher_that_ran(tmp_path):
    assert validate_report(report(tmp_path, ""), required=LAUNCHER) == 1


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_quality_gate_rejects_test_that_did_not_pass(tmp_path, outcome):
    with pytest.raises(ValueError, match="did not pass"):
        validate_report(report(tmp_path, f"<{outcome}/>"), required=LAUNCHER)


def test_quality_gate_rejects_browser_suite_without_launcher(tmp_path):
    path = report(tmp_path, "", name="test_in_process")
    with pytest.raises(ValueError, match="launcher test did not run"):
        validate_report(path, required=LAUNCHER)


def test_quality_gate_rejects_empty_report(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text("<testsuites><testsuite/></testsuites>", encoding="utf-8")
    with pytest.raises(ValueError, match="No tests ran"):
        validate_report(path)


MANDATORY_BROWSER_SUITES = {"browser_web_foundation", "browser_owner_calendar", "browser_owner_setup", "browser_staff_calendar", "browser_guest_booking", "browser_guest_claim"}


@pytest.mark.parametrize("missing_module", sorted(MANDATORY_BROWSER_SUITES))
def test_quality_gate_cli_rejects_missing_browser_file(tmp_path, missing_module):
    # Use a throwaway checkout shape, without moving test files in the project.
    script = tmp_path / "scripts" / "quality_gate.py"
    script.parent.mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts" / script.name, script)
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    for module in MANDATORY_BROWSER_SUITES - {missing_module}:
        (test_dir / f"{module}.py").touch()
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert f"Required browser test files missing: tests/{missing_module}.py" in result.stderr


@pytest.mark.parametrize("new_suite", ["browser_owner_calendar", "browser_another_flow"])
def test_quality_gate_requires_cases_from_each_browser_file(tmp_path, new_suite):
    path = report(tmp_path, "")
    source = f"tests/{new_suite}.py"
    files = frozenset({LAUNCHER[0], source})
    with pytest.raises(ValueError, match=f"No passing tests reported for browser suites: {source}"):
        validate_report(path, required=LAUNCHER, required_files=files)
    path.write_text(path.read_text(encoding="utf-8").replace(
        "</testsuite>", f'<testcase file="{source}" name="test_flow"/></testsuite>'
    ), encoding="utf-8")
    assert validate_report(path, required=LAUNCHER, required_files=files) == 2


def test_quality_gate_accepts_class_based_tests_in_real_pytest_report(tmp_path):
    source = "tests/browser_owner_calendar.py"
    test_file = tmp_path / source
    test_file.parent.mkdir()
    test_file.write_text("class TestCalendar:\n    def test_flow(self):\n        assert True\n", encoding="utf-8")
    path = tmp_path / "report.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-o", "junit_family=xunit1",
                    f"--junitxml={path}", source], cwd=tmp_path, check=True, timeout=15)
    assert validate_report(path, required_files=frozenset({source})) == 1


def test_quality_gate_does_not_count_classname_without_source_file(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text('<testsuite><testcase classname="tests.browser_owner_calendar.TestCalendar" '
                    'name="test_flow"/></testsuite>', encoding="utf-8")
    with pytest.raises(ValueError, match="No passing tests reported for browser suites"):
        validate_report(path, required_files=frozenset({"tests/browser_owner_calendar.py"}))
