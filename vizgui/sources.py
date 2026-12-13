"""Media sources: local folders and on-demand network (SMB) shares.

OS-specific mounting is delegated to the platform layer.
"""
from . import platforms, smb


def mount_smb_entry(entry, timeout=30):
    """Mount a saved SMB entry ({"server", "share", ...}) the way it is set to
    sign in (smb.mount_arguments) and return a local path. Never changes the
    entry, whether the mount works or not."""
    return platforms.mount_share(**smb.mount_arguments(entry), timeout=timeout)


def source_path(source):
    """Resolve a source config entry to a local filesystem path (mounting an SMB
    share on demand). Raises on failure."""
    if source.get("kind") == "smb":
        return mount_smb_entry(source.get("smb", {}))
    return source.get("path")
