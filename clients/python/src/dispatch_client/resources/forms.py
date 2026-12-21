"""``forms`` resource: project intake forms, public tokens and submissions."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import FormCreate, FormPatch, FormSubmit

__all__ = ["FormsResource"]


class FormsResource:
    """Typed wrappers for the ``forms.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "forms.list",
        "forms.create",
        "forms.get",
        "forms.update",
        "forms.delete",
        "forms.regenerate_token",
        "forms.revoke_token",
        "forms.submissions.list",
        "forms.submissions.get",
        "forms.submissions.create",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(self, project_id: int) -> OperationResult:
        """List a project's forms (``forms.list``)."""
        return self._execute("forms.list", path_params={"project_id": project_id})

    def create(self, project_id: int, body: FormCreate) -> OperationResult:
        """Create a form; the response carries the public token once (``forms.create``)."""
        return self._execute("forms.create", path_params={"project_id": project_id}, body=body)

    def get(self, project_id: int, form_id: int) -> OperationResult:
        """Get one form (``forms.get``)."""
        return self._execute(
            "forms.get", path_params={"project_id": project_id, "form_id": form_id}
        )

    def update(self, project_id: int, form_id: int, body: FormPatch) -> OperationResult:
        """Edit a form (``forms.update``)."""
        return self._execute(
            "forms.update",
            path_params={"project_id": project_id, "form_id": form_id},
            body=body,
        )

    def delete(self, project_id: int, form_id: int) -> OperationResult:
        """Delete a form; 204 (``forms.delete``)."""
        return self._execute(
            "forms.delete", path_params={"project_id": project_id, "form_id": form_id}
        )

    def regenerate_token(self, project_id: int, form_id: int) -> OperationResult:
        """Replace the public token (``forms.regenerate_token``)."""
        return self._execute(
            "forms.regenerate_token",
            path_params={"project_id": project_id, "form_id": form_id},
        )

    def revoke_token(self, project_id: int, form_id: int) -> OperationResult:
        """Revoke the public link; 204 (``forms.revoke_token``)."""
        return self._execute(
            "forms.revoke_token", path_params={"project_id": project_id, "form_id": form_id}
        )

    def list_submissions(
        self, project_id: int, form_id: int, *, limit: int = 50, offset: int = 0
    ) -> OperationResult:
        """List submission history (``forms.submissions.list``)."""
        return self._execute(
            "forms.submissions.list",
            path_params={"project_id": project_id, "form_id": form_id},
            query={"limit": limit, "offset": offset},
        )

    def get_submission(self, project_id: int, form_id: int, submission_id: int) -> OperationResult:
        """Get one submission (``forms.submissions.get``)."""
        return self._execute(
            "forms.submissions.get",
            path_params={
                "project_id": project_id,
                "form_id": form_id,
                "submission_id": submission_id,
            },
        )

    def submit(self, project_id: int, form_id: int, body: FormSubmit) -> OperationResult:
        """Submit a form as the caller (``forms.submissions.create``)."""
        return self._execute(
            "forms.submissions.create",
            path_params={"project_id": project_id, "form_id": form_id},
            body=body,
        )
