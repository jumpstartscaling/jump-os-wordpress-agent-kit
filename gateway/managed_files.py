"""Linux-only, single-installation file operations. Never invoke PHP or a shell."""

from __future__ import annotations

import difflib
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

LIMIT = 128 * 1024
ACCESS_ACL = "system.posix_acl_access"
DEFAULT_ACL = "system.posix_acl_default"
HEX = re.compile(r"[0-9a-f]{64}")
ROOT = re.compile(r"(theme|plugin)-([a-z0-9][a-z0-9-]{0,39})")
VERBS = {"read", "diff", "edit", "add", "restore"}
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
PROTECTED = re.compile(
    r"(^|[._-])(wp-config|config|settings|secrets?|credentials?|passwd|passwords?|"
    r"private|tokens?|keys?|auth|database|backup|backups|debug|vendor|node_modules|"
    r"wp-load|wp-login|wp-settings|wp-cron|htaccess|htpasswd|user.ini|env|bak|pem|sql|"
    r"jump-os-wordpress-agent-bridge)([._-]|$)", re.I,
)


class Refused(Exception):
    """Only fixed public reasons and recovery identifiers may leave this boundary."""

    def __init__(self, reason, **receipt):
        super().__init__(reason)
        self.result = {"error": reason, **receipt}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def safe_file(name) -> bool:
    if not isinstance(name, str) or len(name) > 240:
        return False
    parts = name.split("/")
    return (
        len(parts) <= 12
        and all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", p)
                and ".." not in p and not PROTECTED.search(p) for p in parts)
        and not re.search(r"\.(php[0-9]*|phar|phtml|cgi|pl|sh|inc)(\.|/)", name, re.I)
        and Path(name).suffix in {".php", ".css", ".js", ".html", ".txt"}
    )


def canonical_directory(value):
    if not isinstance(value, str):
        raise ValueError("directory required")
    path = Path(value)
    if not path.is_absolute() or str(path.resolve(strict=True)) != value or not path.is_dir() or path == Path("/"):
        raise ValueError("expected a canonical absolute directory")
    return path


def identity(fd):
    st = os.fstat(fd)
    # A bind mount may have the *same* st_dev as the containing directory.
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return [st.st_dev, st.st_ino, int(line.split()[1])]
    raise Refused("mount_identity_unavailable")


@contextmanager
def directory(path, expected=None):
    fd = os.open("/", DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        if expected is not None and identity(fd) != expected:
            raise Refused("directory_changed")
        yield fd
    finally:
        os.close(fd)


def read_regular(parent, name, limit, absent=False, *, allow_access_acl=False):
    try:
        fd = os.open(name, READ, dir_fd=parent)
    except FileNotFoundError:
        if absent:
            return None
        raise Refused("missing_file") from None
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o7000
                or identity(fd)[2] != identity(parent)[2]):
            raise Refused("unsafe_file")
        # The kernel checked access at open. Snapshot files always use the strict default.
        attrs = os.listxattr(fd)
        if attrs and not (allow_access_acl and attrs == [ACCESS_ACL]):
            raise Refused("unsafe_file")
        metadata = {"access_acl": os.getxattr(fd, ACCESS_ACL).hex()} if attrs else {}
        data = stream.read(limit + 1)
        if len(data) > limit or b"\0" in data:
            raise Refused("unsupported_file")
        return {**metadata, "content": data.decode("utf-8"), "sha256": digest(data),
                "mode": stat.S_IMODE(st.st_mode), "uid": st.st_uid, "gid": st.st_gid, "mtime_ns": st.st_mtime_ns}


def default_acl(parent):
    attrs = os.listxattr(parent)
    if set(attrs) - {ACCESS_ACL, DEFAULT_ACL}:
        raise Refused("unsupported_file_metadata")
    return os.getxattr(parent, DEFAULT_ACL).hex() if DEFAULT_ACL in attrs else None


def inherited_metadata(parent, expected_default, owner):
    # Only an approved add reaches here. Let Linux apply the parent's default
    # to an unnamed, empty inode. Never try to calculate or grant permissions.
    if not hasattr(os, "O_TMPFILE"):
        raise Refused("unsupported_file_metadata")
    fd = os.open(".", os.O_TMPFILE | os.O_RDWR, 0o644, dir_fd=parent)
    try:
        st = os.fstat(fd)
        mode = stat.S_IMODE(st.st_mode)
        if (os.listxattr(fd) != [ACCESS_ACL] or default_acl(parent) != expected_default
                or (st.st_uid, st.st_gid) != owner or mode & ~0o644 or not mode & 0o400):
            raise Refused("unsupported_file_metadata")
        return {"mode": mode, "access_acl": os.getxattr(fd, ACCESS_ACL).hex()}
    finally:
        os.close(fd)


@contextmanager
def private_workspace(parent):
    """Restrict traversal even when the payload ACL permits other readers."""
    name = ".jump-" + secrets.token_hex(16)
    os.mkdir(name, 0o700, dir_fd=parent)
    try:
        work = os.open(name, DIRECTORY, dir_fd=parent)
        try:
            st = os.fstat(work)
            if (st.st_uid != os.geteuid() or st.st_mode & 0o077 or identity(work)[2] != identity(parent)[2]
                    or not os.path.samestat(st, os.stat(name, dir_fd=parent, follow_symlinks=False))):
                raise Refused("unsafe_workspace")
            # A directory default ACL can remove owner execute. Restore it only
            # on this new, private directory and retain inherited setgid.
            if st.st_mode & 0o700 != 0o700:
                os.fchmod(work, 0o700 | (st.st_mode & stat.S_ISGID))
            if os.fstat(work).st_mode & 0o777 != 0o700:
                raise Refused("unsafe_workspace")
            yield work
        finally:
            os.close(work)
    finally:
        os.rmdir(name, dir_fd=parent)


def persist(parent, name, data, mode=0o600, owner=None, replace=False, guard=None, mtime_ns=None,
            access_acl=None):
    """Write out of view, fsync, then publish. link() refuses to clobber an addition."""
    with private_workspace(parent) as work:
        publish(work, parent, name, data, mode, owner, replace, guard, mtime_ns, access_acl)
    os.fsync(parent)


def publish(work, parent, name, data, mode, owner, replace, guard, mtime_ns, access_acl):
    temporary = "payload"
    inherited = access_acl is not None and not replace
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                 0o644 if inherited else 0o600, dir_fd=work)
    try:
        with os.fdopen(fd, "wb") as out:
            if inherited and (os.listxattr(fd) != [ACCESS_ACL] or os.getxattr(fd, ACCESS_ACL).hex() != access_acl):
                raise Refused("unsupported_file_metadata")
            out.write(data)
            out.flush()
            if owner and not inherited:
                os.fchown(fd, *owner)
            attrs = os.listxattr(fd)
            if access_acl is not None:
                if not owner or attrs not in ([], [ACCESS_ACL]):
                    raise Refused("unsupported_file_metadata")
                # Linux sets the mode from the ACL. chmod here could change the mask
                # or expose the file through an unrelated inherited ACL.
                if replace:
                    os.setxattr(fd, ACCESS_ACL, bytes.fromhex(access_acl))
            else:
                if attrs:
                    raise Refused("unsupported_file_metadata")
                os.fchmod(fd, mode)
            if mtime_ns is not None:
                os.utime(fd, ns=(os.fstat(fd).st_atime_ns, mtime_ns))
            os.fsync(fd)
            if guard:
                guard()
            # A restored access ACL may include a named writer. Check both the
            # opened inode and its directory entry immediately before publication.
            if (os.listxattr(fd) != ([ACCESS_ACL] if access_acl is not None else [])
                    or (access_acl is not None and os.getxattr(fd, ACCESS_ACL).hex() != access_acl)):
                raise Refused("unsupported_file_metadata")
            st = os.fstat(fd)
            if (stat.S_IMODE(st.st_mode) != mode or (owner and (st.st_uid, st.st_gid) != owner)
                    or (mtime_ns is not None and st.st_mtime_ns != mtime_ns)):
                raise Refused("unsupported_file_metadata")
            named = os.stat(temporary, dir_fd=work, follow_symlinks=False)
            if (st.st_nlink != 1 or not os.path.samestat(st, named) or st.st_ctime_ns != named.st_ctime_ns
                    or os.pread(fd, len(data) + 1, 0) != data):
                raise Refused("file_changed")
            if replace:
                os.replace(temporary, name, src_dir_fd=work, dst_dir_fd=parent)
            else:
                os.link(temporary, name, src_dir_fd=work, dst_dir_fd=parent, follow_symlinks=False)
    finally:
        try:
            os.unlink(temporary, dir_fd=work)
        except FileNotFoundError:
            pass
    os.fsync(work)


def patch(label, before, after):
    def lines(s):
        # Preserve CRLF and the absence of a terminal newline.
        parts = s.split("\n")
        return [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])

    output = difflib.unified_diff(
        lines(before["content"] if before else ""), lines(after),
        fromfile="a/" + label if before else "/dev/null", tofile="b/" + label,
    )
    return "".join(s if s.endswith("\n") else s + "\n\\ No newline at end of file\n" for s in output)


class Store:
    """Content-addressed, single-use snapshots outside the document root."""

    def __init__(self, installation, snapshots, scope, installation_id):
        self.installation = canonical_directory(installation)
        self.snapshots = canonical_directory(snapshots)
        if self.snapshots.is_relative_to(self.installation) or self.installation.is_relative_to(self.snapshots):
            raise ValueError("snapshots must be separate")
        with directory(self.installation) as site, directory(self.snapshots) as vault:
            self.site_id, self.vault_id = identity(site), identity(vault)
            if installation_id != f"{self.site_id[0]}:{self.site_id[1]}":
                raise ValueError("installation identity mismatch")
            st = os.fstat(vault)
            if st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise ValueError("snapshots must be private to the gateway")
        self.scope = {**scope, "installation": str(self.installation), "device_inode": self.site_id[:2]}

    @contextmanager
    def locked(self):
        with directory(self.snapshots, self.vault_id) as vault:
            fcntl.flock(vault, fcntl.LOCK_EX)
            with directory(self.installation, self.site_id) as site:
                yield site, vault

    def save(self, vault, record):
        data = encoded({"scope": self.scope, "nonce": secrets.token_hex(16), **record})
        key = digest(data)
        persist(vault, key, data)
        if self.load(vault, key) != json.loads(data):
            raise Refused("snapshot_verification_failed")
        return key

    def load(self, vault, key):
        if not HEX.fullmatch(key):
            raise Refused("invalid_snapshot")
        blob = read_regular(vault, key, LIMIT * 8)
        if blob["sha256"] != key:
            raise Refused("snapshot_corrupted")
        record = json.loads(blob["content"])
        if record["scope"] != self.scope:
            raise Refused("wrong_site")
        return record

    @staticmethod
    def consume(vault, key):
        os.rename(key, key + ".restored", src_dir_fd=vault, dst_dir_fd=vault)
        os.fsync(vault)


class Root:
    def __init__(self, store, name, files, *, preserve_access_acl=False):
        match = ROOT.fullmatch(name)
        if not match or match[2] == "jump-os-wordpress-agent-bridge" or not isinstance(files, dict):
            raise ValueError("invalid managed root")
        self.kind, self.slug = match.groups()
        self.prefix = ("wp-content", self.kind + "s", self.slug)
        self.store, self.name, self.files = store, name, files
        self.preserve_access_acl = preserve_access_acl
        self.root_id = None
        for file, actions in files.items():
            if (not safe_file(file) or not isinstance(actions, list) or not actions or set(actions) - VERBS
                    or (set(actions) & {"edit", "add"} and not {"diff", "restore"} <= set(actions))):
                raise ValueError("unsafe managed file or missing diff and restore")
        with store.locked() as (site, _), self.parent(site, "") as parent:
            self.root_id = identity(parent)

    @contextmanager
    def parent(self, site, file):
        fd = os.dup(site)
        try:
            for i, part in enumerate((*self.prefix, *file.split("/")[:-1])):
                child = os.open(part, DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
                current = identity(fd)
                if current[2] != self.store.site_id[2]:
                    raise Refused("mount_crossing")
                if i == len(self.prefix) - 1 and self.root_id and current != self.root_id:
                    raise Refused("root_changed")
            yield fd
        finally:
            os.close(fd)

    def check(self, site, parent, file, before):
        with self.parent(site, file) as fresh:
            actual = read_regular(fresh, Path(file).name, LIMIT, True, allow_access_acl=self.preserve_access_acl)
            if actual and before and "mtime_ns" not in before:
                actual.pop("mtime_ns")
            if identity(fresh) != identity(parent) or actual != before:
                raise Refused("file_changed")

    def call(self, site, vault, action, args, approved_php):
        if self.store.scope["environment"] != "staging" and action not in {"read", "diff"}:
            raise Refused("read_only_site")
        file = args["file"]
        if not safe_file(file) or action not in self.files.get(file, []):
            raise Refused("file_not_granted")
        with self.parent(site, file) as parent:
            name = Path(file).name
            before = read_regular(parent, name, LIMIT, True,
                                  allow_access_acl=(action == "read" or self.preserve_access_acl))
            if action == "read":
                if before is None:
                    raise Refused("missing_file")
                return {"file": file, "content": before["content"], "sha256": before["sha256"]}
            if action == "restore":
                return self.restore(site, vault, parent, file, before, args)
            content = args["content"]
            data = content.encode()
            if not file.endswith(".php") and b"<?" in data:
                raise Refused("unexpected_executable_content")
            if len(data) > LIMIT or b"\0" in data or not data:
                raise Refused("unsupported_content")
            if before and before["content"] == content:
                raise Refused("unchanged")
            label = "/".join((*self.prefix, file))
            diff = patch(label, before, content)
            receipt = {"file": file, "before_sha256": before["sha256"] if before else "missing",
                       "after_sha256": digest(data), "diff": diff, "diff_sha256": digest(diff.encode())}
            inherited = None
            if before:
                metadata = {k: before[k] for k in ("uid", "gid", "mode", "access_acl") if k in before}
            else:
                st = os.fstat(parent)
                metadata = {"mode": 0o644, "uid": os.geteuid(),
                            "gid": st.st_gid if st.st_mode & stat.S_ISGID else os.getegid()}
                if self.preserve_access_acl:
                    inherited = default_acl(parent)
            if self.preserve_access_acl:
                receipt["metadata_sha256"] = digest(encoded({**metadata, "default_acl": inherited}))
            if file.endswith(".php"):
                # Bind approval to the full pre/post images, including lines outside the hunks.
                receipt["approval_sha256"] = digest(encoded({
                    "scope": self.store.scope, "path": label,
                    "before": receipt["before_sha256"], "after": receipt["after_sha256"],
                    "patch": receipt["diff_sha256"],
                    **({"metadata": receipt["metadata_sha256"]} if self.preserve_access_acl else {}),
                }))
            if action == "diff":
                return receipt
            if ((action == "edit") != bool(before) or args["before_sha256"] != receipt["before_sha256"]
                    or args["diff_sha256"] != receipt["diff_sha256"]
                    or (self.preserve_access_acl and args["metadata_sha256"] != receipt["metadata_sha256"])):
                raise Refused("preview_mismatch")
            if file.endswith(".php") and receipt["approval_sha256"] not in approved_php:
                raise Refused("php_diff_not_approved")
            if inherited is not None:
                metadata.update(inherited_metadata(parent, inherited, (metadata["uid"], metadata["gid"])))
            elif "access_acl" not in metadata and DEFAULT_ACL in os.listxattr(parent):
                # Refuse known incompatible inheritance before creating a receipt.
                raise Refused("unsupported_file_metadata")

            def guard():
                self.check(site, parent, file, before)
                if self.preserve_access_acl and before is None and default_acl(parent) != inherited:
                    raise Refused("file_changed")

            after = {**metadata, "sha256": receipt["after_sha256"]}
            key = self.store.save(vault, {"root": self.name, "file": file, "before": before,
                                          "after": after, "parent": identity(parent)[:2]})
            try:
                persist(parent, name, data, metadata["mode"], (metadata["uid"], metadata["gid"]),
                        bool(before), guard, None, metadata.get("access_acl"))
                self.check(site, parent, file, {**after, "content": content})
            except (Refused, OSError, UnicodeError) as exc:
                raise Refused("verify_change_before_retry", snapshot_id=key, after_sha256=after["sha256"]) from exc
            return {**receipt, "snapshot_id": key}

    def restore(self, site, vault, parent, file, current, args):
        key = args["snapshot_id"]
        record = self.store.load(vault, key)
        if (record.get("root") != self.name or record.get("file") != file
                or identity(parent)[:2] != record["parent"] or not current
                or args["after_sha256"] != current["sha256"]
                or record["after"] != {k: v for k, v in current.items() if k not in ("content", "mtime_ns")}):
            raise Refused("snapshot_mismatch")
        before = record["before"]
        self.check(site, parent, file, current)
        if before is None:
            os.unlink(Path(file).name, dir_fd=parent)
        else:
            persist(parent, Path(file).name, before["content"].encode(), before["mode"],
                    (before["uid"], before["gid"]), True,
                    lambda: self.check(site, parent, file, current), before["mtime_ns"], before.get("access_acl"))
        os.fsync(parent)
        self.check(site, parent, file, before)
        self.store.consume(vault, key)
        return {"restored": True, "file": file, "sha256": before["sha256"] if before else "missing"}
