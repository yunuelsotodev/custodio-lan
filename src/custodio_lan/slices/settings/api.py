"""Superficie pública del slice de configuración."""

from custodio_lan.slices.settings.models import (
    DEFAULT_JOB_ID,
    SCHEMA_VERSION,
    AppSettings,
    ClusterSettings,
    NasSettings,
    NodeRole,
    ScheduleSettings,
    SettingsError,
    SettingsValidationError,
    SmtpSecurity,
    SmtpSettings,
    SourceFolder,
)
from custodio_lan.slices.settings.ports import SecretProtector
from custodio_lan.slices.settings.repository import VersionedConfigRepository
from custodio_lan.slices.settings.service import SettingsService
from custodio_lan.slices.settings.validation import (
    normalize_time,
    parse_clock_time,
    validate_destination_folder_name,
    validate_settings,
)

__all__ = [
    "DEFAULT_JOB_ID",
    "SCHEMA_VERSION",
    "AppSettings",
    "ClusterSettings",
    "NasSettings",
    "NodeRole",
    "ScheduleSettings",
    "SecretProtector",
    "SettingsError",
    "SettingsService",
    "SettingsValidationError",
    "SmtpSecurity",
    "SmtpSettings",
    "SourceFolder",
    "VersionedConfigRepository",
    "normalize_time",
    "parse_clock_time",
    "validate_destination_folder_name",
    "validate_settings",
]
