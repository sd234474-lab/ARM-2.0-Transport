"""Write-once originals on a private POSIX volume, addressed by ARM logical keys."""

import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from app.arm2.document_file_storage import OriginalMetadata, StorageUnavailable, original_parts

try:
    import fcntl
except ImportError:  # Fail closed when directory handles and locking are unavailable.
    fcntl = None


@contextmanager
def directory(parent, parts, *, create=False):
    """Walk relative to pinned descriptors. A symlink can never become an ancestor."""
    fd = os.dup(parent)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                else:
                    os.fsync(fd)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def private_entry(info):
    return info.st_uid == os.geteuid() and not info.st_mode & 0o077


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def temporary_name(name):
    if name.startswith(".arm2-upload-"):
        raise StorageUnavailable("Имя зарезервировано для временной записи")
    return ".arm2-upload-" + hashlib.sha256(name.encode()).hexdigest()


def discard_temporary(parent, temp):
    try:
        info = os.stat(temp, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or not private_entry(info):
        raise StorageUnavailable("Временная запись оригинала не прошла проверку")
    os.unlink(temp, dir_fd=parent)


@contextmanager
def original_at(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not private_entry(info):
            raise StorageUnavailable("Оригинал не является защищённым файлом")
        yield stream, info


def measured(source, target=None):
    checksum, size = hashlib.sha256(), 0
    while block := source.read(64 * 1024):
        checksum.update(block)
        size += len(block)
        if target is not None:
            target.write(block)
    return checksum.hexdigest(), size


def checked_bytes(source, info, target=None):
    checksum, size = measured(source, target)
    if size != info.st_size or identity(os.fstat(source.fileno())) != identity(info):
        raise StorageUnavailable("Оригинал изменился во время проверки")
    return checksum, size


class LocalDocumentStorage:
    def __init__(self, path: Path | None, logical_root: str):
        if fcntl is None or os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            raise StorageUnavailable("LOCAL требует файловых дескрипторов и блокировок POSIX")
        if path is None or not path.is_absolute() or path == path.parent or ".." in path.parts:
            raise StorageUnavailable("Отдельный корень локальных оригиналов не настроен")
        self.path = path
        self.logical_root = logical_root

    @contextmanager
    def _root(self, *, write=False):
        anchor = os.open(self.path.anchor, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with directory(anchor, self.path.parts[1:]) as root:
                if not private_entry(os.fstat(root)):
                    raise StorageUnavailable("Каталог оригиналов должен принадлежать сервису и иметь права 0700")
                fcntl.flock(root, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
                try:
                    yield root
                finally:
                    fcntl.flock(root, fcntl.LOCK_UN)
        finally:
            os.close(anchor)

    def metadata(self, ref: str) -> OriginalMetadata | None:
        *parents, name = original_parts(ref, self.logical_root)
        with self._root() as root:
            try:
                with directory(root, parents) as parent, original_at(parent, name) as (source, info):
                    checksum, size = checked_bytes(source, info)
                    return {"type": "file", "sha256": checksum, "size": size}
            except FileNotFoundError:
                return None

    def upload(self, path: Path, ref: str, digest: str):
        *parents, name = original_parts(ref, self.logical_root)
        with self._root(write=True) as root, directory(root, parents, create=True) as parent:
            temp = temporary_name(name)
            discard_temporary(parent, temp)  # Only this key's abandoned private write can be retried.
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as target, path.open("rb") as source:
                    sha, size = checked_bytes(source, os.fstat(source.fileno()), target)
                    if sha != digest:
                        raise StorageUnavailable("Временный файл не прошёл проверку целостности")
                    target.flush()
                    os.fsync(target.fileno())
                try:
                    # link creates the final name atomically and never replaces an existing entry.
                    os.link(temp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                except FileExistsError:
                    with original_at(parent, name) as (source, info):
                        if checked_bytes(source, info) != (digest, size):
                            raise StorageUnavailable("Существующий оригинал не совпадает; перезапись запрещена") from None
            finally:
                os.unlink(temp, dir_fd=parent)
                os.fsync(parent)

    def download_document(self, ref: str, target: Path, digest: str, size: int):
        *parents, name = original_parts(ref, self.logical_root)
        with (
            self._root() as root, directory(root, parents) as parent,
            original_at(parent, name) as (source, info),
        ):
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as copy:
                if checked_bytes(source, info, copy) != (digest, size):
                    raise StorageUnavailable("Оригинал не прошёл проверку целостности")

    def trash_exchange_file(self, ref: str, digest: str):
        *parents, name = original_parts(ref, self.logical_root)
        with self._root(write=True) as root:
            try:
                with directory(root, parents) as parent, original_at(parent, name) as (source, info):
                    checksum, _ = checked_bytes(source, info)
                    if checksum != digest or identity(os.stat(name, dir_fd=parent, follow_symlinks=False)) != identity(info):
                        raise StorageUnavailable("Оригинал изменён; очистка запрещена")
                    # A process killed between link and unlink may leave the temporary hard link.
                    discard_temporary(parent, temporary_name(name))
                    os.unlink(name, dir_fd=parent)
                    os.fsync(parent)
            except FileNotFoundError:
                pass  # Only absence inside the verified root is a completed retry.
