from __future__ import annotations

import json

import polars as pl
import pytest
from typer.testing import CliRunner

from dsdiff import __version__
from dsdiff import cli as cli_module

runner = CliRunner()


def _csv(tmp_path, name, frame):
    path = tmp_path / name
    frame.write_csv(path)
    return path


def test_version():
    result = runner.invoke(cli_module.app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_diff_identical_reports_no_differences(tmp_path):
    frame = pl.DataFrame({"x": [1, 2, 3], "g": ["a", "b", "a"]})
    a = _csv(tmp_path, "a.csv", frame)
    b = _csv(tmp_path, "b.csv", frame)
    result = runner.invoke(cli_module.app, ["diff", str(a), str(b)])
    assert result.exit_code == 0
    assert "no differences" in result.stdout


def test_diff_added_column_json(tmp_path):
    a = _csv(tmp_path, "a.csv", pl.DataFrame({"x": [1, 2, 3]}))
    b = _csv(tmp_path, "b.csv", pl.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]}))
    result = runner.invoke(cli_module.app, ["diff", str(a), str(b), "--json"])
    assert result.exit_code == 0
    findings = json.loads(result.stdout)
    assert any(f["kind"] == "column_added" and f["column"] == "y" for f in findings)


def test_diff_check_fails_on_schema_change(tmp_path):
    a = _csv(tmp_path, "a.csv", pl.DataFrame({"x": [1, 2, 3]}))
    b = _csv(tmp_path, "b.csv", pl.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]}))
    result = runner.invoke(cli_module.app, ["diff", str(a), str(b), "--check"])
    assert result.exit_code == cli_module.EXIT_BLOCKING


def test_diff_markdown_output(tmp_path):
    a = _csv(tmp_path, "a.csv", pl.DataFrame({"x": [1, 2, 3]}))
    b = _csv(tmp_path, "b.csv", pl.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]}))
    result = runner.invoke(cli_module.app, ["diff", str(a), str(b), "--markdown"])
    assert result.exit_code == 0
    assert "| severity |" in result.stdout


def test_profile_then_diff_against_baseline(tmp_path):
    data = _csv(tmp_path, "data.csv", pl.DataFrame({"x": [float(i) for i in range(50)]}))
    baseline = tmp_path / "baseline.json"
    result = runner.invoke(cli_module.app, ["profile", str(data), "-o", str(baseline)])
    assert result.exit_code == 0
    assert baseline.exists()

    shifted = _csv(
        tmp_path, "shifted.csv", pl.DataFrame({"x": [float(i) + 1000 for i in range(50)]})
    )
    result = runner.invoke(cli_module.app, ["diff", str(baseline), str(shifted), "--json"])
    assert result.exit_code == 0
    findings = json.loads(result.stdout)
    assert any(f["kind"] == "drift" for f in findings)


def test_diff_missing_file_is_bad_input(tmp_path):
    a = _csv(tmp_path, "a.csv", pl.DataFrame({"x": [1, 2, 3]}))
    result = runner.invoke(cli_module.app, ["diff", str(a), str(tmp_path / "missing.csv")])
    assert result.exit_code == cli_module.EXIT_BAD_INPUT


@pytest.mark.parametrize("save_baseline", [False, True])
def test_diff_rejects_matching_header_only_inputs(tmp_path, save_baseline):
    old = tmp_path / "empty-old.csv"
    new = tmp_path / "empty-new.csv"
    old.write_text("group\n", encoding="utf-8")
    new.write_text("group\n", encoding="utf-8")

    baseline = old
    if save_baseline:
        baseline = tmp_path / "baseline.json"
        make_profile = runner.invoke(cli_module.app, ["profile", str(old), "-o", str(baseline)])
        assert make_profile.exit_code == cli_module.EXIT_OK

    result = runner.invoke(cli_module.app, ["diff", str(baseline), str(new), "--json", "--check"])

    assert result.exit_code == cli_module.EXIT_BAD_INPUT
    assert "PSI requires at least one bin or category" in result.stderr
    assert result.stdout == ""
    assert "Traceback" not in result.output


def test_diff_keeps_numeric_drift_alongside_an_all_null_category(tmp_path):
    old = tmp_path / "old.csv"
    new = tmp_path / "new.csv"
    old.write_text("amount,group\n1,\n2,\n3,\n", encoding="utf-8")
    new.write_text("amount,group\n101,\n102,\n103,\n", encoding="utf-8")

    result = runner.invoke(cli_module.app, ["diff", str(old), str(new), "--json", "--check"])

    assert result.exit_code == cli_module.EXIT_BLOCKING
    (finding,) = json.loads(result.stdout)
    assert finding["column"] == "amount"
    assert finding["severity"] == "high"
    assert finding["psi"] == pytest.approx(9.210314938179645)


def test_diff_does_not_skip_empty_bins_when_only_one_column_has_rows(tmp_path):
    old = tmp_path / "empty.csv"
    new = tmp_path / "all-null.csv"
    old.write_text("anchor,group\n", encoding="utf-8")
    new.write_text("anchor,group\nred,\nblue,\n", encoding="utf-8")

    result = runner.invoke(cli_module.app, ["diff", str(old), str(new), "--json", "--check"])

    assert result.exit_code == cli_module.EXIT_BAD_INPUT
    assert "PSI requires at least one bin or category" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("empty_baseline", [False, True])
def test_diff_preserves_one_sided_psi_fallback(tmp_path, empty_baseline):
    empty = tmp_path / "empty.csv"
    data = tmp_path / "data.csv"
    empty.write_text("group\n", encoding="utf-8")
    data.write_text("group\nred\nred\nred\nblue\n", encoding="utf-8")
    old, new = (empty, data) if empty_baseline else (data, empty)

    result = runner.invoke(cli_module.app, ["diff", str(old), str(new), "--json", "--check"])

    assert result.exit_code == cli_module.EXIT_BLOCKING
    (drift,) = [finding for finding in json.loads(result.stdout) if finding["kind"] == "drift"]
    assert drift["column"] == "group"
    assert drift["severity"] == "high"
    assert drift["psi"] == pytest.approx(0.27465307216702745)
