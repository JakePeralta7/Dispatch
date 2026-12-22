"""Admin runtime settings API models (secrets are write-only)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

SettingFieldType = Literal["boolean", "string", "integer", "enum", "list"]


class SettingsFieldRead(BaseModel):
    """Public metadata for one runtime setting (never a secret value)."""

    key: str
    label: str
    description: str
    type: SettingFieldType
    options: list[str] | None = None
    min: int | None = None
    max: int | None = None
    default: Any = None
    restart_required: bool = False
    secret: bool = False
    configured: bool = False
    #: UI group this field belongs to (additive; old clients may ignore it).
    group: str | None = None
    #: Effective disclosure flag, inherited from the field's group.
    advanced: bool = False


class SettingsGroupRead(BaseModel):
    """Presentational group metadata inside a section.

    Additive to the settings API: `keys` are not repeated here because each
    field already carries `group`; the UI joins on that id. `anchor` is the
    stable deep-link id the web UI uses for the group.
    """

    id: str
    title: str
    description: str
    advanced: bool = False
    visible_when: dict[str, str] | None = None
    note: str | None = None
    anchor: str


class SettingsSectionRead(BaseModel):
    id: str
    title: str
    description: str
    fields: list[SettingsFieldRead]
    #: Ordered groups partitioning `fields` (empty only for legacy metadata).
    groups: list[SettingsGroupRead] = []


class SettingsRead(BaseModel):
    """Current revision, section/field metadata, and safe values.

    `values` contains non-secret runtime values plus `<secret>_configured`
    booleans; secret values and ciphertext are never present.
    """

    revision: int
    sections: list[SettingsSectionRead]
    values: dict[str, Any]


class SettingsUpdate(BaseModel):
    """Optimistic update body: expected revision plus partial runtime values."""

    model_config = ConfigDict(populate_by_name=True)

    expected_revision: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("expected_revision", "revision"),
    )
    values: dict[str, Any]


class SettingsUpdateOut(SettingsRead):
    """PUT result: new revision/state plus keys requiring a restart to apply."""

    restart_required: list[str]
