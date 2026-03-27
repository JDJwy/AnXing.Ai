from __future__ import annotations

from core.rag.indexer import SourceMapping
from core.rag.manager import _project_key


def _build_project_key(mappings: list[SourceMapping]) -> str:
    return _project_key(
        mappings=mappings,
        provider="openai",
        model="text-embedding-3-small",
        base_url=None,
        dimension=None,
    )


def test_project_key_stable_with_same_source_identity_and_different_source_path(tmp_path) -> None:
    path_a = tmp_path / "run_a" / "source"
    path_b = tmp_path / "run_b" / "source"
    path_a.mkdir(parents=True, exist_ok=True)
    path_b.mkdir(parents=True, exist_ok=True)

    key_a = _build_project_key(
        [
            SourceMapping(
                source_path=str(path_a),
                workspace_root="/workspace/source",
                source_identity="tenant/project/target@rev1",
            )
        ]
    )
    key_b = _build_project_key(
        [
            SourceMapping(
                source_path=str(path_b),
                workspace_root="/workspace/source",
                source_identity="tenant/project/target@rev1",
            )
        ]
    )

    assert key_a == key_b


def test_project_key_changes_when_source_identity_changes(tmp_path) -> None:
    source_path = tmp_path / "source"
    source_path.mkdir(parents=True, exist_ok=True)

    key_a = _build_project_key(
        [
            SourceMapping(
                source_path=str(source_path),
                workspace_root="/workspace/source",
                source_identity="tenant/project/target@rev1",
            )
        ]
    )
    key_b = _build_project_key(
        [
            SourceMapping(
                source_path=str(source_path),
                workspace_root="/workspace/source",
                source_identity="tenant/project/target@rev2",
            )
        ]
    )

    assert key_a != key_b


def test_project_key_falls_back_to_source_path_when_source_identity_missing(tmp_path) -> None:
    path_a = tmp_path / "run_a" / "source"
    path_b = tmp_path / "run_b" / "source"
    path_a.mkdir(parents=True, exist_ok=True)
    path_b.mkdir(parents=True, exist_ok=True)

    key_a = _build_project_key(
        [
            SourceMapping(
                source_path=str(path_a),
                workspace_root="/workspace/source",
            )
        ]
    )
    key_b = _build_project_key(
        [
            SourceMapping(
                source_path=str(path_b),
                workspace_root="/workspace/source",
            )
        ]
    )

    assert key_a != key_b
