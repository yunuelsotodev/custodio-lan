"""Errores del dominio de respaldos."""

from __future__ import annotations

from custodio_lan.shared.errors import AppError


class BackupError(AppError):
    """Error base de una ejecución de respaldo."""


class BackupScanError(BackupError):
    """No se pudo leer una carpeta o un archivo de origen."""


class BackupCopyError(BackupError):
    """No se pudo copiar o verificar un archivo."""


class BackupIntegrityError(BackupError):
    """La huella del archivo copiado no coincide con el origen."""


class SourceChangedError(BackupError):
    """El archivo cambió mientras se estaba copiando."""


class DestinationExistsError(BackupError):
    """El destino ya existe; nunca se sobrescribe."""


class BackupCancelledError(BackupError):
    """El usuario detuvo la ejecución del respaldo."""


class BackupNetworkError(BackupError):
    """Se perdió el acceso al destino de red durante la copia."""


class ManifestError(BackupError):
    """El manifiesto no se pudo leer o no es válido."""


class NetworkAccessError(BackupError):
    """No se pudo autenticar o acceder al recurso compartido del NAS."""
