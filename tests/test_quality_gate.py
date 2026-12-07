from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from scripts.quality_gate import LAUNCHER, validate_report


def report(tmp_path, inner, *, module=LAUNCHER[0], name=LAUNCHER[1]):
    path = tmp_path / "report.xml"
    path.write_text(
        f'<testsuites><testsuite><testcase classname="{module}" name="{name}">'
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


@pytest.mark.parametrize("missing_module", ["browser_web_foundation", "browser_owner_calendar"])
def test_quality_gate_cli_rejects_missing_browser_file(tmp_path, missing_module):
    # Use a throwaway checkout shape, without moving test files in the project.
    script = tmp_path / "scripts" / "quality_gate.py"
    script.parent.mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts" / script.name, script)
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    for module in {"browser_web_foundation", "browser_owner_calendar"} - {missing_module}:
        (test_dir / f"{module}.py").touch()
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert f"Required browser test files missing: tests/{missing_module}.py" in result.stderr


@pytest.mark.parametrize("new_suite", ["browser_owner_calendar", "browser_another_flow"])
def test_quality_gate_requires_cases_from_each_browser_file(tmp_path, new_suite):
    path = report(tmp_path, "")
    modules = frozenset({LAUNCHER[0], new_suite})
    with pytest.raises(ValueError, match=f"No passing tests reported for browser suites: {new_suite}"):
        validate_report(path, required=LAUNCHER, required_modules=modules)
    path.write_text(path.read_text(encoding="utf-8").replace(
        "</testsuite>", f'<testcase classname="tests.{new_suite}" name="test_flow"/></testsuite>'
    ), encoding="utf-8")
    assert validate_report(path, required=LAUNCHER, required_modules=modules) == 2
