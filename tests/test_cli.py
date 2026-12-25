from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from conftest import make_dbpf_v2

from sims4mcp.cli import cli
from sims4mcp.gamedata import STBL
from sims4mcp.models import Career, Household, HouseholdFunds, SaveFile, Sim, SimAge
from sims4mcp.protos import FileSerialization_pb2


def _make_mock_save() -> SaveFile:
    sim = Sim(
        id=1,
        first_name="Test",
        last_name="Sim",
        age=SimAge.ADULT,
        traits=["Active"],
        career=Career(name="Athlete", level=3),
        money=5000,
    )
    hh = Household(id=10, name="Test Family", funds=HouseholdFunds(5000.0), sims=[sim])
    return SaveFile(path=Path("/fake/test.save"), name="test_save", households=[hh])


class TestInfoCommand:
    def test_info_output(self) -> None:
        runner = CliRunner()
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["info"])
        assert result.exit_code == 0
        assert "Sims:" in result.output
        assert "Test Family" in result.output

    def test_info_with_path(self, tmp_path: Path) -> None:
        save_file = tmp_path / "test.save"
        save_file.write_bytes(b"")
        runner = CliRunner()
        with patch("sims4mcp.cli.load_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["info", str(save_file)])
        assert result.exit_code == 0


class TestSimsCommand:
    def test_sims_lists_all(self) -> None:
        runner = CliRunner()
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["sims"])
        assert result.exit_code == 0
        assert "Test Sim" in result.output
        assert "Active" in result.output  # trait
        assert "Athlete" in result.output  # career

    def test_sims_by_id(self) -> None:
        runner = CliRunner()
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["sims", "--sim-id", "1"])
        assert result.exit_code == 0
        assert "Test Sim" in result.output

    def test_sims_by_id_not_found(self) -> None:
        runner = CliRunner()
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["sims", "--sim-id", "999"])
        assert result.exit_code == 1
        assert "not found" in result.output.lower()

    def test_sims_by_name_not_found(self) -> None:
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = CliRunner().invoke(cli, ["sims", "--name", "nobody"])
        assert result.exit_code == 1
        assert "'nobody'" in result.output

    def test_sims_not_found_names_both_filters(self) -> None:
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = CliRunner().invoke(cli, ["sims", "--sim-id", "1", "--name", "bob"])
        assert result.exit_code == 1
        assert "ID 1 and a name containing 'bob' not found" in result.output


class TestFailures:
    def test_unreadable_save_has_a_message_not_a_traceback(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.save"
        bad.write_bytes(b"junk")
        result = CliRunner().invoke(cli, ["info", str(bad)])
        assert result.exit_code == 1
        assert "Error: Cannot read" in result.output and "Not a DBPF file" in result.output

    def test_build_names_without_game_files(self, tmp_path: Path) -> None:
        result = CliRunner().invoke(cli, ["build-names", str(tmp_path)])
        assert result.exit_code == 1
        assert "Error: No Simulation" in result.output

    @pytest.mark.parametrize("content", [b"junk", make_dbpf_v2([(STBL, b"STBL\x05\x00")])])
    def test_build_names_names_the_damaged_translation(
        self, tmp_path: Path, content: bytes
    ) -> None:
        simulation = tmp_path / "Data" / "Simulation" / "SimulationFullBuild0.package"
        simulation.parent.mkdir(parents=True)
        simulation.write_bytes(make_dbpf_v2([]))
        bad = tmp_path / "bad.package"
        bad.write_bytes(content)
        out = tmp_path / "names.json"
        result = CliRunner().invoke(cli, ["build-names", str(tmp_path), str(bad), "-o", str(out)])
        assert result.exit_code == 1
        assert "Error: Cannot read" in result.output and "bad.package" in result.output
        assert not out.exists()

    def test_piped_output_holds_any_name(self, tmp_path: Path) -> None:
        sgd = FileSerialization_pb2.SaveGameData()
        sgd.households.add(household_id=1, name="Trần Đại")
        save = tmp_path / "vi.save"
        save.write_bytes(make_dbpf_v2([(0xD, sgd.SerializeToString())]))
        # An ANSI code page, as Windows gives a pipe by default.
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
        args = [sys.executable, "-m", "sims4mcp", "households", str(save)]
        out = subprocess.run(args, env=env, capture_output=True, check=True).stdout
        assert "Trần Đại" in out.decode("utf-8")


class TestHouseholdsCommand:
    def test_households_output(self) -> None:
        runner = CliRunner()
        with patch("sims4mcp.cli._resolve_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["households"])
        assert result.exit_code == 0
        assert "Test Family" in result.output
        assert "Test Sim" in result.output

    def test_households_with_path(self, tmp_path: Path) -> None:
        save_file = tmp_path / "test.save"
        save_file.write_bytes(b"")
        runner = CliRunner()
        with patch("sims4mcp.cli.load_save", return_value=_make_mock_save()):
            result = runner.invoke(cli, ["households", str(save_file)])
        assert result.exit_code == 0


class TestHelp:
    def test_help_shows_commands(self) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "info" in result.output
        assert "sims" in result.output
        assert "households" in result.output


def test_every_command_names_a_sim_without_a_name(unnamed_save: Path) -> None:
    runner = CliRunner()
    info = runner.invoke(cli, ["info", str(unnamed_save)]).output
    assert "    (unnamed) (adult)\n    Doc (adult)\n" in info
    households = runner.invoke(cli, ["households", str(unnamed_save)]).output
    assert "Sims: Bob Roe, (unnamed), Doc\n" in households
    found = runner.invoke(cli, ["sims", "--name", "unnamed", str(unnamed_save)])
    assert found.exit_code == 0
    assert "[1003] (unnamed)\n" in found.output
