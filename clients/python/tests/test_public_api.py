"""The top-level package exports the public models the README uses."""

from __future__ import annotations

from pathlib import Path

import dispatch_client


def test_readme_quickstart_import_is_exported() -> None:
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "from dispatch_client import DispatchClient, TaskCreate" in readme

    from dispatch_client import DispatchClient, TaskCreate

    assert DispatchClient is dispatch_client.DispatchClient
    assert TaskCreate is dispatch_client.TaskCreate


def test_every_exported_name_resolves() -> None:
    """Behavior: every name in dispatch_client.__all__ resolves on the package.

    Failure: an exported symbol is renamed, dropped or mis-declared so
    documented consumer imports break.
    """
    assert dispatch_client.__all__
    missing = [name for name in dispatch_client.__all__ if not hasattr(dispatch_client, name)]
    assert missing == []


def test_wire_and_task_models_are_exported_at_the_top_level() -> None:
    expected = {
        "CommentCreate",
        "CommentRead",
        "ItemsCommentRead",
        "ItemsStatusRead",
        "ItemsTaskRead",
        "Priority",
        "ProjectRead",
        "TaskCreate",
        "TaskDetailRead",
        "TaskKeyRead",
        "TaskMove",
        "TaskPatch",
        "TaskRead",
        "UserRead",
    }
    assert expected <= set(dispatch_client.__all__)
    for name in expected:
        assert getattr(dispatch_client, name) is not None
