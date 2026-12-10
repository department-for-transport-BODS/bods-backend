from pathlib import Path

import pytest

from tools.build_scripts import create_requirements_files


def test_etl_requirements_use_separate_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    root = create_requirements_files.ROOT_DIR
    exports: list[tuple[str, Path]] = []

    def record_export(group: str, path: Path) -> None:
        exports.append((group, path))

    monkeypatch.setattr(
        create_requirements_files,
        "LAMBDA_BASE_DIRS",
        [root / "src/fares_etl", root / "src/timetables_etl"],
    )
    monkeypatch.setattr(create_requirements_files, "export_requirements", record_export)

    create_requirements_files.export_requirements_for_lambdas(
        create_requirements_files.get_dependency_groups()
    )

    assert ("fares_etl", root / "src/fares_etl/etl") in exports
    assert ("etl", root / "src/timetables_etl/etl") in exports


def test_dependency_free_periodic_lambdas_still_export_requirements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_dir = create_requirements_files.ROOT_DIR / "src/periodic_tasks"
    exports: list[tuple[str, Path]] = []

    def record_export(group: str, path: Path) -> None:
        exports.append((group, path))

    monkeypatch.setattr(create_requirements_files, "LAMBDA_BASE_DIRS", [base_dir])
    monkeypatch.setattr(create_requirements_files, "export_requirements", record_export)

    create_requirements_files.export_requirements_for_lambdas(
        create_requirements_files.get_dependency_groups()
    )

    for name in (
        "naptan_cache_id_updater",
        "consolidate_tracks_batcher",
        "consolidate_tracks_updater",
        "consolidate_tracks_stat_reporter",
    ):
        assert (name, base_dir / name) in exports
