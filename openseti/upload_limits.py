"""Attachment limits shared by the desk, public downloads and HTTP server."""
FILE_MAX = 16 << 20
MAX_FILES = 64
REPORT_MAX = 256 << 20
# A 16 MiB file takes 21.34 MiB in base64, plus its JSON envelope.
REQUEST_MAX = 24 << 20
