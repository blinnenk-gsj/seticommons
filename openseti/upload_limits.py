"""Attachment limits shared by the desk, public downloads and HTTP server."""
FILE_MAX = 16 << 20
# A pipeline version is source code plus small frozen tables: all its files together. Its zip is built in memory.
VERSION_MAX = 48 << 20


def storage_full() -> bool:
    """Whether the data volume has less free space than OPENSETI_DISK_FLOOR_MB: uploads are refused then, so
    the database and the logs keep the room they need. The quotas alone do not know the size of the disk."""
    import shutil
    from . import config
    floor = int(config.settings.disk_floor_mb) * 2**20
    if floor <= 0:
        return False
    try:
        return shutil.disk_usage(config.settings.data_dir).free < floor
    except OSError:
        return False
MAX_FILES = 64
REPORT_MAX = 256 << 20
# A 16 MiB file takes 21.34 MiB in base64, plus its JSON envelope.
REQUEST_MAX = 24 << 20
