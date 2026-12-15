"""Local administrator inventory. No HTTP routes, PHP execution or content output."""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat

from .managed_files import (ACCESS_ACL, DEFAULT_ACL, DIRECTORY, LIMIT, READ, ROOT, Refused,
                            Root, identity, read_regular, safe_file)
from .managed_lifecycle import Lifecycle


def component(parent, name):
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    if identity(fd)[2] != identity(parent)[2]:
        os.close(fd)
        raise Refused("mount_crossing")
    return fd


def header(parent, name, field):
    fd = os.open(name, READ, dir_fd=parent)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o7000
                or identity(fd)[2] != identity(parent)[2] or set(os.listxattr(fd)) - {ACCESS_ACL}):
            raise Refused("unsafe_component")
        data = os.read(fd, 8192)
        return bool(re.search(rb"(?im)^[ \t/*#@]*" + field + rb":[ \t]*\S", data))
    finally:
        os.close(fd)


def extensions(site):
    """Find candidate theme directories and plugin entry points. Never infer activation."""
    result = {"themes": [], "plugins": [], "review_separately": []}
    content = component(site, "wp-content")
    try:
        for kind in ("theme", "plugin"):
            collection = component(content, kind + "s")
            try:
                for slug in sorted(os.listdir(collection)):
                    if slug.startswith(".") or slug in {"index.php", "jump-os-wordpress-agent-bridge"}:
                        continue
                    if not ROOT.fullmatch(kind + "-" + slug):
                        result["review_separately"].append(kind + "/" + slug)
                        continue
                    try:
                        folder = component(collection, slug)
                        try:
                            if kind == "theme":
                                if header(folder, "style.css", b"Theme Name"):
                                    result["themes"].append(slug)
                                else:
                                    result["review_separately"].append(kind + "/" + slug)
                            else:
                                found = []
                                for name in sorted(os.listdir(folder)):
                                    if (name.endswith(".php") and safe_file(name)
                                            and header(folder, name, b"Plugin Name")):
                                        found.append(slug + "/" + name)
                                if found:
                                    result["plugins"].extend(found)
                                else:
                                    result["review_separately"].append(kind + "/" + slug)
                        finally:
                            os.close(folder)
                    except (OSError, Refused):
                        result["review_separately"].append(kind + "/" + slug)
            finally:
                os.close(collection)
    finally:
        os.close(content)
    return result


def source_catalog(folder, rows, prefix=""):
    """List eligible names in explicitly bound roots, without reading file bodies."""
    for name in sorted(os.listdir(folder)):
        path = prefix + name
        if len(rows) >= 5000:
            raise Refused("inventory_limit")
        st = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode) and safe_file(path + "/asset.css"):
            child = component(folder, name)
            try:
                source_catalog(child, rows, path + "/")
            finally:
                os.close(child)
        if not (safe_file(path) and stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                and not st.st_mode & 0o7000 and st.st_size <= LIMIT):
            continue
        fd = os.open(name, READ, dir_fd=folder)
        try:
            if not os.path.samestat(os.fstat(fd), st) or identity(fd)[2] != identity(folder)[2]:
                raise Refused("inventory_changed")
            attrs = set(os.listxattr(fd))
            if not attrs - {ACCESS_ACL}:
                rows.append({"file": path, "bytes": st.st_size, "access_acl": ACCESS_ACL in attrs})
        finally:
            os.close(fd)


def inspect(config, policy, *, catalog=False):
    connector = config.mcp
    store = connector.store
    rows = []
    # Pin roots before taking the operation lock. Root construction also locks the vault.
    roots = {name: Root(store, name, files, preserve_access_acl=policy.get("preserve_access_acl", False))
             for name, files in policy["roots"].items()}
    for name in policy.get("lifecycle", {}):
        operation = connector.handlers[name].args[0]
        for command in operation.commands.values():
            Lifecycle.check_wrapper(command)
    with store.locked() as (site, vault):
        if os.listxattr(vault) or not os.access(".", os.W_OK | os.X_OK, dir_fd=vault, effective_ids=True):
            raise Refused("private_vault_unavailable")
        result = {"files": rows, "lifecycle": sorted(policy.get("lifecycle", {}))}
        if catalog:
            result["installed_candidates"] = extensions(site)
            result["source_candidates"] = {}
        for key, root in roots.items():
            if catalog:
                with root.parent(site, "") as folder:
                    source_catalog(folder, result["source_candidates"].setdefault(key, []))
            for file, actions in root.files.items():
                with root.parent(site, file) as parent:
                    granted = {verb for verb in actions if any(key + "-" + verb in names
                               for names in connector.grants.values())}
                    meta = read_regular(parent, Path(file).name, LIMIT, absent=True, allow_access_acl=True)
                    writable = os.access(".", os.W_OK | os.X_OK, dir_fd=parent, effective_ids=True)
                    acl = bool(meta and "access_acl" in meta)
                    owner = not meta or (meta["uid"] == os.geteuid()
                                         and meta["gid"] in {os.getegid(), *os.getgroups()})
                    inherited = DEFAULT_ACL in os.listxattr(parent)
                    issues = []
                    if not meta and "add" not in actions:
                        issues.append("missing")
                    if acl and not root.preserve_access_acl and granted - {"read"}:
                        issues.append("acl_preview_disabled")
                    if granted & {"edit", "add", "restore"}:
                        if not writable or not owner:
                            issues.append("cannot_preserve_ownership_or_publish")
                        if inherited and not acl and (meta or not root.preserve_access_acl):
                            issues.append("unsupported_inheritance")
                    rows.append({"root": key, "file": file, "exists": bool(meta), "access_acl": acl,
                                 "directory_default_acl": inherited, "directory_writable": writable,
                                 "can_retain_owner": owner, "granted": sorted(granted), "issues": issues})
    return result
