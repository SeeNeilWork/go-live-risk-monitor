"""Load a readiness snapshot from YAML or from a directory of CSV files."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import yaml

from golive_watch.errors import SnapshotError
from golive_watch.models import (
    Defect,
    DefectSeverity,
    DefectStatus,
    Enrollment,
    EnrollmentStatus,
    Interface,
    InterfaceStatus,
    Policy,
    Program,
    Snapshot,
    Workstream,
    WorkstreamStatus,
)
from golive_watch.text import parse_date

POLICY_FIELDS = (
    "training_completion_pct",
    "training_window_days",
    "interface_blocking_within_days",
    "enrollment_lead_days",
    "enrollment_blocking_within_days",
    "defect_age_days",
    "escalation_after_days",
    "noncritical_watch_within_days",
    "score_penalty_blocking",
    "score_penalty_high",
    "score_penalty_watch",
    "score_penalty_cap",
    "snapshot_max_age_days",
)

# Policy fields a snapshot may leave out. Older files stay valid and get the default.
OPTIONAL_POLICY = {
    "snapshot_max_age_days": Policy.snapshot_max_age_days,
}

INT_POLICY = {
    "snapshot_max_age_days",
    "training_window_days",
    "interface_blocking_within_days",
    "enrollment_lead_days",
    "enrollment_blocking_within_days",
    "defect_age_days",
    "escalation_after_days",
    "noncritical_watch_within_days",
    "score_penalty_blocking",
    "score_penalty_high",
    "score_penalty_watch",
    "score_penalty_cap",
}

WORKSTREAM_FIELDS = {
    "id",
    "name",
    "owner",
    "status",
    "due",
    "critical_path",
    "completion_pct",
    "dependencies",
    "staff_required",
    "staff_complete",
    "note",
    "interfaces",
    "enrollments",
}
INTERFACE_FIELDS = {"id", "name", "kind", "critical", "status", "last_tested", "notes"}
ENROLLMENT_FIELDS = {"id", "payer", "top_payer", "volume_pct", "status"}
DEFECT_FIELDS = {"id", "title", "severity", "status", "workstream", "workstream_id", "opened", "owner"}
PROGRAM_FIELDS = {"name", "product", "summary", "go_live", "as_of", "sites"}


def load_snapshot(path: str | Path) -> Snapshot:
    """Load YAML (.yaml/.yml) or a directory that holds the CSV set."""
    source = Path(path)
    if not source.exists():
        raise SnapshotError(f"No snapshot at {source}.")
    if source.is_dir():
        snapshot = _load_csv_dir(source)
    elif source.suffix.lower() in {".yaml", ".yml"}:
        snapshot = _load_yaml(source)
    elif source.suffix.lower() == ".csv":
        raise SnapshotError(
            f"{source.name} is one CSV file. Point at the directory that holds "
            "program.csv, workstreams.csv, interfaces.csv, enrollments.csv, and defects.csv."
        )
    else:
        raise SnapshotError(f"Cannot read {source.name}. Use a .yaml file or a CSV directory.")
    return Snapshot(
        program=snapshot.program,
        policy=snapshot.policy,
        workstreams=snapshot.workstreams,
        defects=snapshot.defects,
        source=str(source),
    )


def _load_yaml(path: Path) -> Snapshot:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SnapshotError(f"{path.name} should be a mapping with program, policy, and workstreams.")
    _reject_unknown(raw, {"program", "policy", "workstreams", "defects"}, path.name)
    return _build_snapshot(
        program=_mapping(raw.get("program"), "program"),
        policy=_mapping(raw.get("policy"), "policy"),
        workstreams=_list_of_mappings(raw.get("workstreams"), "workstreams"),
        defects=_list_of_mappings(raw.get("defects", []), "defects"),
    )


def _load_csv_dir(directory: Path) -> Snapshot:
    program_rows = _read_table(directory / "program.csv", ("key", "value"))
    program: dict[str, Any] = {}
    policy: dict[str, Any] = {}
    weights: dict[str, Any] = {}
    for row in program_rows:
        key = row["key"].strip()
        value = row["value"].strip()
        if not key:
            continue
        if key == "sites":
            program["sites"] = [part.strip() for part in value.split("|") if part.strip()]
        elif key.startswith("weight_"):
            weights[key.removeprefix("weight_")] = _number(value, key)
        elif key in POLICY_FIELDS:
            policy[key] = value
        elif key in PROGRAM_FIELDS:
            program[key] = value
        else:
            raise SnapshotError(f"Unknown key {key!r} in program.csv.")
    policy["weights"] = weights
    workstreams = []
    for row in _read_table(
        directory / "workstreams.csv",
        ("id", "name", "owner", "status", "due", "critical_path", "completion_pct", "dependencies"),
    ):
        item = dict(row)
        deps = item.get("dependencies", "").strip()
        item["dependencies"] = [part.strip() for part in deps.split("|") if part.strip()]
        item["critical_path"] = item.get("critical_path", "")
        item["interfaces"] = []
        item["enrollments"] = []
        workstreams.append(item)
    by_id = {item["id"].strip(): item for item in workstreams}
    for row in _read_table(
        directory / "interfaces.csv",
        ("id", "workstream_id", "name", "kind", "critical", "status"),
    ):
        owner = by_id.get(row["workstream_id"].strip())
        if owner is None:
            raise SnapshotError(
                f"Interface {row['id']!r} is on unknown workstream {row['workstream_id']!r}."
            )
        owner["interfaces"].append(
            {
                "id": row["id"],
                "name": row["name"],
                "kind": row["kind"],
                "critical": row["critical"],
                "status": row["status"],
                "last_tested": row.get("last_tested", ""),
                "notes": row.get("notes", ""),
            }
        )
    for row in _read_table(
        directory / "enrollments.csv",
        ("id", "workstream_id", "payer", "top_payer", "volume_pct", "status"),
    ):
        owner = by_id.get(row["workstream_id"].strip())
        if owner is None:
            raise SnapshotError(
                f"Enrollment {row['id']!r} is on unknown workstream {row['workstream_id']!r}."
            )
        owner["enrollments"].append(
            {
                "id": row["id"],
                "payer": row["payer"],
                "top_payer": row["top_payer"],
                "volume_pct": row["volume_pct"],
                "status": row["status"],
            }
        )
    defects = []
    for row in _read_table(
        directory / "defects.csv",
        ("id", "title", "severity", "status", "workstream_id", "opened", "owner"),
    ):
        defects.append(
            {
                "id": row["id"],
                "title": row["title"],
                "severity": row["severity"],
                "status": row["status"],
                "workstream_id": row["workstream_id"],
                "opened": row["opened"],
                "owner": row["owner"],
            }
        )
    return _build_snapshot(program, policy, workstreams, defects)


def load_scenario(directory: str | Path) -> list[Snapshot]:
    """Load every YAML snapshot in a directory, earliest check date first."""
    folder = Path(directory)
    if not folder.is_dir():
        raise SnapshotError(f"No scenario directory at {folder}.")
    paths = sorted(folder.glob("*.yaml")) + sorted(folder.glob("*.yml"))
    if not paths:
        raise SnapshotError(f"{folder} has no YAML snapshots.")
    snapshots = [load_snapshot(path) for path in paths]
    snapshots.sort(key=lambda item: (item.program.as_of, item.program.name))
    return snapshots


def _build_snapshot(
    program: dict[str, Any],
    policy: dict[str, Any],
    workstreams: list[dict[str, Any]],
    defects: list[dict[str, Any]],
) -> Snapshot:
    built_program = _build_program(program)
    built_policy = _build_policy(policy)
    built_workstreams = tuple(_build_workstream(item) for item in workstreams)
    built_defects = tuple(_build_defect(item) for item in defects)
    _validate(built_program, built_policy, built_workstreams, built_defects)
    return Snapshot(
        program=built_program,
        policy=built_policy,
        workstreams=built_workstreams,
        defects=built_defects,
    )


def _build_program(raw: dict[str, Any]) -> Program:
    _reject_unknown(raw, PROGRAM_FIELDS, "program")
    _require(raw, ("name", "product", "go_live", "as_of", "sites"), "program")
    sites = raw["sites"]
    if isinstance(sites, str):
        sites = [part.strip() for part in sites.split("|") if part.strip()]
    if not isinstance(sites, list) or not sites or not all(isinstance(item, str) and item.strip() for item in sites):
        raise SnapshotError("program.sites needs at least one site name.")
    return Program(
        name=_text(raw["name"], "program.name"),
        product=_text(raw["product"], "program.product"),
        summary=_text(raw.get("summary", ""), "program.summary", allow_empty=True),
        go_live=parse_date(raw["go_live"], "program.go_live"),
        as_of=parse_date(raw["as_of"], "program.as_of"),
        sites=tuple(item.strip() for item in sites),
    )


def _build_policy(raw: dict[str, Any]) -> Policy:
    weights = raw.get("weights", {})
    if not isinstance(weights, dict):
        raise SnapshotError("policy.weights should be a mapping of workstream id to weight.")
    unknown = set(raw) - set(POLICY_FIELDS) - {"weights"}
    if unknown:
        names = ", ".join(sorted(unknown))
        raise SnapshotError(f"Unknown policy field(s): {names}.")
    values: dict[str, Any] = {}
    for name in POLICY_FIELDS:
        if name not in raw:
            if name in OPTIONAL_POLICY:
                values[name] = OPTIONAL_POLICY[name]
                continue
            raise SnapshotError(f"policy.{name} is required.")
        number = _number(raw[name], f"policy.{name}")
        if number < 0:
            raise SnapshotError(f"policy.{name} cannot be negative.")
        if name in OPTIONAL_POLICY and name in INT_POLICY and not number.is_integer():
            raise SnapshotError(f"policy.{name} needs a whole number of days.")
        values[name] = int(number) if name in INT_POLICY else float(number)
    if not 0 <= values["training_completion_pct"] <= 100:
        raise SnapshotError("policy.training_completion_pct must be between 0 and 100.")
    return Policy(
        **values,
        weights={str(key): float(_number(value, f"weight {key}")) for key, value in weights.items()},
    )


def _build_workstream(raw: dict[str, Any]) -> Workstream:
    _reject_unknown(raw, WORKSTREAM_FIELDS, f"workstream {raw.get('id', '')}".strip())
    _require(
        raw,
        ("id", "name", "owner", "status", "due", "critical_path", "completion_pct"),
        f"workstream {raw.get('id', '')}".strip(),
    )
    staff_required = _optional_int(raw.get("staff_required"), f"{raw['id']}.staff_required")
    staff_complete = _optional_int(raw.get("staff_complete"), f"{raw['id']}.staff_complete")
    if (staff_required is None) != (staff_complete is None):
        raise SnapshotError(f"Workstream {raw['id']!r} needs both staff_required and staff_complete, or neither.")
    if staff_required is not None and staff_complete is not None and staff_complete > staff_required:
        raise SnapshotError(f"Workstream {raw['id']!r} has more staff complete than required.")
    dependencies = raw.get("dependencies", [])
    if not isinstance(dependencies, list) or not all(isinstance(item, str) for item in dependencies):
        raise SnapshotError(f"Workstream {raw['id']!r} dependencies should be a list of ids.")
    completion = _number(raw["completion_pct"], f"{raw['id']}.completion_pct")
    return Workstream(
        id=_text(raw["id"], "workstream id"),
        name=_text(raw["name"], f"{raw['id']}.name"),
        owner=_text(raw["owner"], f"{raw['id']}.owner"),
        status=_enum(WorkstreamStatus, raw["status"], f"{raw['id']}.status"),
        due=parse_date(raw["due"], f"{raw['id']}.due"),
        critical_path=_bool(raw["critical_path"], f"{raw['id']}.critical_path"),
        completion_pct=float(completion),
        dependencies=tuple(item.strip() for item in dependencies if item.strip()),
        interfaces=tuple(_build_interface(item) for item in _list_of_mappings(raw.get("interfaces", []), "interfaces")),
        enrollments=tuple(
            _build_enrollment(item) for item in _list_of_mappings(raw.get("enrollments", []), "enrollments")
        ),
        staff_required=staff_required,
        staff_complete=staff_complete,
        note=_text(raw.get("note", ""), f"{raw['id']}.note", allow_empty=True),
    )


def _build_interface(raw: dict[str, Any]) -> Interface:
    _reject_unknown(raw, INTERFACE_FIELDS, f"interface {raw.get('id', '')}".strip())
    _require(raw, ("id", "name", "kind", "critical", "status"), f"interface {raw.get('id', '')}".strip())
    last = raw.get("last_tested")
    if last is None or (isinstance(last, str) and not last.strip()):
        last_tested = None
    else:
        last_tested = parse_date(last, f"{raw['id']}.last_tested")
    return Interface(
        id=_text(raw["id"], "interface id"),
        name=_text(raw["name"], f"{raw['id']}.name"),
        kind=_text(raw["kind"], f"{raw['id']}.kind"),
        critical=_bool(raw["critical"], f"{raw['id']}.critical"),
        status=_enum(InterfaceStatus, raw["status"], f"{raw['id']}.status"),
        last_tested=last_tested,
        notes=_text(raw.get("notes", ""), f"{raw['id']}.notes", allow_empty=True),
    )


def _build_enrollment(raw: dict[str, Any]) -> Enrollment:
    _reject_unknown(raw, ENROLLMENT_FIELDS, f"enrollment {raw.get('id', '')}".strip())
    _require(raw, ("id", "payer", "top_payer", "volume_pct", "status"), f"enrollment {raw.get('id', '')}".strip())
    volume = _number(raw["volume_pct"], f"{raw['id']}.volume_pct")
    return Enrollment(
        id=_text(raw["id"], "enrollment id"),
        payer=_text(raw["payer"], f"{raw['id']}.payer"),
        top_payer=_bool(raw["top_payer"], f"{raw['id']}.top_payer"),
        volume_pct=float(volume),
        status=_enum(EnrollmentStatus, raw["status"], f"{raw['id']}.status"),
    )


def _build_defect(raw: dict[str, Any]) -> Defect:
    _reject_unknown(raw, DEFECT_FIELDS, f"defect {raw.get('id', '')}".strip())
    workstream_id = raw.get("workstream_id", raw.get("workstream"))
    if not workstream_id:
        raise SnapshotError(f"Defect {raw.get('id', '')!r} needs a workstream.")
    _require(raw, ("id", "title", "severity", "status", "opened", "owner"), f"defect {raw.get('id', '')}".strip())
    return Defect(
        id=_text(raw["id"], "defect id"),
        title=_text(raw["title"], f"{raw['id']}.title"),
        severity=_enum(DefectSeverity, raw["severity"], f"{raw['id']}.severity"),
        status=_enum(DefectStatus, raw["status"], f"{raw['id']}.status"),
        workstream_id=_text(workstream_id, f"{raw['id']}.workstream"),
        opened=parse_date(raw["opened"], f"{raw['id']}.opened"),
        owner=_text(raw["owner"], f"{raw['id']}.owner"),
    )


def _validate(
    program: Program,
    policy: Policy,
    workstreams: tuple[Workstream, ...],
    defects: tuple[Defect, ...],
) -> None:
    if not workstreams:
        raise SnapshotError("The snapshot needs at least one workstream.")
    _unique((item.id for item in workstreams), "workstream")
    ids = {item.id for item in workstreams}
    interface_ids: list[str] = []
    enrollment_ids: list[str] = []
    for workstream in workstreams:
        if workstream.id in workstream.dependencies:
            raise SnapshotError(f"Workstream {workstream.id!r} cannot depend on itself.")
        missing = [dep for dep in workstream.dependencies if dep not in ids]
        if missing:
            raise SnapshotError(
                f"Workstream {workstream.id!r} depends on {missing[0]!r}, which is not in the snapshot."
            )
        if not 0 <= workstream.completion_pct <= 100:
            raise SnapshotError(f"Workstream {workstream.id!r} completion_pct must be between 0 and 100.")
        interface_ids.extend(item.id for item in workstream.interfaces)
        enrollment_ids.extend(item.id for item in workstream.enrollments)
        for enrollment in workstream.enrollments:
            if not 0 <= enrollment.volume_pct <= 100:
                raise SnapshotError(f"Enrollment {enrollment.id!r} volume_pct must be between 0 and 100.")
    _unique(interface_ids, "interface")
    _unique(enrollment_ids, "enrollment")
    _unique((item.id for item in defects), "defect")
    for defect in defects:
        if defect.workstream_id not in ids:
            raise SnapshotError(
                f"Defect {defect.id!r} is on unknown workstream {defect.workstream_id!r}."
            )
    weight_ids = set(policy.weights)
    if weight_ids != ids:
        missing = sorted(ids - weight_ids)
        extra = sorted(weight_ids - ids)
        detail = []
        if missing:
            detail.append(f"missing {', '.join(missing)}")
        if extra:
            detail.append(f"unknown {', '.join(extra)}")
        raise SnapshotError("policy.weights must name each workstream exactly once (" + "; ".join(detail) + ").")
    total = sum(policy.weights.values())
    if abs(total - 100) > 0.01:
        raise SnapshotError(f"policy.weights must sum to 100. They sum to {total:g}.")
    if program.go_live is None or program.as_of is None:
        raise SnapshotError("program.go_live and program.as_of are required.")


def _read_table(path: Path, required: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.exists():
        raise SnapshotError(f"Missing {path.name}.")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise SnapshotError(f"{path.name} has no header row.")
        fields = [name.strip() for name in reader.fieldnames]
        missing = [name for name in required if name not in fields]
        if missing:
            raise SnapshotError(f"{path.name} is missing columns: {', '.join(missing)}.")
        rows = []
        for raw in reader:
            if raw is None or all(not (value or "").strip() for value in raw.values()):
                continue
            rows.append({(key or "").strip(): (value or "").strip() for key, value in raw.items()})
        return rows


def _mapping(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SnapshotError(f"{field_name} should be a mapping.")
    return value


def _list_of_mappings(value: object, field_name: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise SnapshotError(f"{field_name} should be a list.")
    rows = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise SnapshotError(f"{field_name}[{index}] should be a mapping.")
        rows.append(item)
    return rows


def _require(raw: dict[str, Any], fields: tuple[str, ...], where: str) -> None:
    missing = [name for name in fields if raw.get(name) in (None, "")]
    if missing:
        raise SnapshotError(f"{where} is missing {missing[0]}.")


def _reject_unknown(raw: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise SnapshotError(f"Unknown field {unknown[0]!r} on {where}.")


def _text(value: object, field_name: str, *, allow_empty: bool = False) -> str:
    if value is None:
        if allow_empty:
            return ""
        raise SnapshotError(f"{field_name} is empty.")
    text = str(value).strip()
    if not text and not allow_empty:
        raise SnapshotError(f"{field_name} is empty.")
    return text


def _number(value: object, field_name: str) -> float:
    if isinstance(value, bool) or value is None or value == "":
        raise SnapshotError(f"{field_name} needs a number.")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise SnapshotError(f"{field_name} needs a number, not {value!r}.") from exc


def _optional_int(value: object, field_name: str) -> int | None:
    if value is None or value == "":
        return None
    number = _number(value, field_name)
    if not number.is_integer():
        raise SnapshotError(f"{field_name} needs a whole number.")
    if number < 0:
        raise SnapshotError(f"{field_name} cannot be negative.")
    return int(number)


def _bool(value: object, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "y", "1"}:
            return True
        if text in {"false", "no", "n", "0"}:
            return False
    raise SnapshotError(f"{field_name} should be true or false, not {value!r}.")


def _enum(enum_cls: type, value: object, field_name: str):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise SnapshotError(f"{field_name} is empty.")
    text = str(value).strip().lower()
    try:
        return enum_cls(text)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_cls)
        raise SnapshotError(f"{field_name} is {value!r}. Expected one of: {allowed}.") from exc


def _unique(values, label: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise SnapshotError(f"Duplicate {label} id {value!r}.")
        seen.add(value)
