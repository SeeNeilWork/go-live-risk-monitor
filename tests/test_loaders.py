from dataclasses import replace
from pathlib import Path

import pytest

from golive_watch.errors import SnapshotError
from golive_watch.loaders import load_scenario, load_snapshot
from golive_watch.serialize import write_csv

ROOT = Path(__file__).parents[1]
SCENARIO = ROOT / "data" / "scenario"


def test_scenario_files_load_in_check_date_order():
    snapshots = load_scenario(SCENARIO)
    assert [item.days_to_go_live for item in snapshots] == [30, 14, 3]
    assert snapshots[0].program.name == "Sableford Medical Group"
    assert snapshots[0].program.product == "Fieldnote"


def test_committed_csv_example_matches_the_first_checkpoint():
    example = ROOT / "data" / "examples" / "t30"
    original = load_snapshot(SCENARIO / "t30.yaml")
    loaded = load_snapshot(example)
    assert replace(loaded, source="") == replace(original, source="")


def test_yaml_and_csv_round_trip(tmp_path: Path):
    original = load_snapshot(SCENARIO / "t30.yaml")
    write_csv(original, tmp_path)
    loaded = load_snapshot(tmp_path)
    assert replace(loaded, source="") == replace(original, source="")


def test_loader_errors(tmp_path: Path):
    with pytest.raises(SnapshotError, match="No snapshot"):
        load_snapshot(tmp_path / "missing.yaml")

    lone = tmp_path / "workstreams.csv"
    lone.write_text("id\n", encoding="utf-8")
    with pytest.raises(SnapshotError, match="directory"):
        load_snapshot(lone)

    bad = tmp_path / "bad.yaml"
    bad.write_text("program: []\n", encoding="utf-8")
    with pytest.raises(SnapshotError, match="program"):
        load_snapshot(bad)

    original = (SCENARIO / "t30.yaml").read_text(encoding="utf-8")
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text(original.replace("owner: Maya Chen", "owner: Maya Chen\n  nickname: May", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="nickname"):
        load_snapshot(unknown)

    weights = tmp_path / "weights.yaml"
    weights.write_text(original.replace("cutover: 10", "cutover: 9", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="sum to 100"):
        load_snapshot(weights)

    duplicate = tmp_path / "duplicate.yaml"
    duplicate.write_text(original.replace("id: DEF-009", "id: DEF-014", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="Duplicate defect"):
        load_snapshot(duplicate)

    dependency = tmp_path / "dependency.yaml"
    dependency.write_text(
        original.replace("dependencies:\n  - training", "dependencies:\n  - not-a-workstream", 1),
        encoding="utf-8",
    )
    with pytest.raises(SnapshotError, match="not-a-workstream"):
        load_snapshot(dependency)

    status = tmp_path / "status.yaml"
    status.write_text(original.replace("status: in_progress", "status: sideways", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="sideways"):
        load_snapshot(status)


def test_csv_directory_reports_a_missing_column(tmp_path: Path):
    write_csv(load_snapshot(SCENARIO / "t14.yaml"), tmp_path)
    rows = (tmp_path / "defects.csv").read_text(encoding="utf-8").splitlines()
    header = rows[0].replace(",owner", "")
    body = [",".join(line.split(",")[:-1]) for line in rows[1:]]
    (tmp_path / "defects.csv").write_text("\n".join([header, *body]) + "\n", encoding="utf-8")
    with pytest.raises(SnapshotError, match="owner"):
        load_snapshot(tmp_path)


def test_staff_counts_and_completion_are_checked(tmp_path: Path):
    original = (SCENARIO / "t30.yaml").read_text(encoding="utf-8")
    too_many = tmp_path / "staff.yaml"
    too_many.write_text(original.replace("staff_complete: 84", "staff_complete: 400", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="staff complete"):
        load_snapshot(too_many)

    out_of_range = tmp_path / "pct.yaml"
    out_of_range.write_text(original.replace("completion_pct: 70", "completion_pct: 140", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="completion_pct"):
        load_snapshot(out_of_range)
