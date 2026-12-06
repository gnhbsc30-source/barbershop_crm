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
