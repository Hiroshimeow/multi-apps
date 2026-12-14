from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .profile_policy import MAX_PROFILES_PER_APP, newest_profiles, profile_auto_start


# The launcher never writes the whole YAML file through safe_dump. That would
# silently destroy user comments and unrelated formatting.
_SAVE_LOCK = threading.RLock()
_SAFE_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")


class _IndentDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def _args_list(value):
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    raise ValueError("Profile args must be a string or a list")


def _profile_id(args, existing_ids):
    # A port is a useful, stable profile name for a multi-port server.
    combined = " ".join(args)
    match = re.search(r"(?:^|\s)(?:--port|-p)(?:=|\s+)(\d{1,5})(?=\s|$)", combined)
    base = "port-" + match.group(1) if match else "profile"
    if base not in existing_ids:
        return base
    index = 2
    while f"{base}-{index}" in existing_ids:
        index += 1
    return f"{base}-{index}"


def _find_app_node(document, app_id):
    if not isinstance(document, yaml.MappingNode):
        raise ValueError("YAML root must be a mapping")
    apps = next(
        (value for key, value in document.value if key.value == "apps"),
        None,
    )
    if not isinstance(apps, yaml.SequenceNode):
        raise ValueError("YAML apps must be a sequence")
    for index, node in enumerate(apps.value):
        if not isinstance(node, yaml.MappingNode):
            continue
        fields = {key.value: value.value for key, value in node.value
                  if isinstance(key, yaml.ScalarNode) and isinstance(value, yaml.ScalarNode)}
        if fields.get("id") == app_id or fields.get("name") == app_id:
            return index, node
    raise ValueError(f"App {app_id!r} not found in YAML")


def _profiles_block(profiles, indentation):
    raw = yaml.dump(
        profiles,
        Dumper=_IndentDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).rstrip()
    spaces = " " * indentation
    nested = " " * (indentation + 2)
    return [f"{spaces}profiles:\n"] + [
        f"{nested}{line}\n" for line in raw.splitlines()
    ]


def save_launch_profile(
    config_path, app_id, *, args, auto_start, profile_id=None
):
    """Atomically update just one app's YAML profile block, preserving the rest.

    Returns (saved profile, all profiles). Never edits running processes.
    """
    path = Path(config_path).expanduser().resolve()
    args = _args_list(args)
    chosen = str(profile_id or "").strip()
    if chosen and not _SAFE_ID.fullmatch(chosen):
        raise ValueError("Invalid profile identifier")

    with _SAVE_LOCK:
        original_bytes = path.read_bytes()
        original = original_bytes.decode("utf-8-sig")
        document = yaml.compose(original)
        before = yaml.safe_load(original)
        index, node = _find_app_node(document, str(app_id))
        if not isinstance(before, dict) or not isinstance(before.get("apps"), list):
            raise ValueError("Invalid launcher YAML")
        raw_app = before["apps"][index]
        if not isinstance(raw_app, dict):
            raise ValueError("Invalid app mapping")
        profiles = deepcopy(raw_app.get("profiles") or [])
        if not isinstance(profiles, list):
            raise ValueError("profiles must be a list")
        for entry in profiles:
            if not isinstance(entry, dict) or not _SAFE_ID.fullmatch(str(entry.get("id", ""))):
                raise ValueError("Unsupported profile entry")
        # Old YAML may contain more than four entries. Keep only its newest
        # four without altering live runs; successful saves persist this cap.
        profiles = newest_profiles(profiles)

        match_idx = next(
            (i for i, item in enumerate(profiles) if item["id"] == chosen),
            None,
        ) if chosen else None
        if chosen and match_idx is None:
            raise ValueError(f"Profile {chosen!r} no longer exists")
        if match_idx is None:
            match_idx = next(
                (i for i, item in enumerate(profiles) if _args_list(item.get("args", [])) == args),
                None,
            )
        if match_idx is None:
            # New manual launch: one new saved profile per unique argument set.
            # FIFO eviction affects saved choices only, never existing processes.
            if len(profiles) >= MAX_PROFILES_PER_APP:
                profiles.pop(0)
            chosen = _profile_id(args, {str(item["id"]) for item in profiles})
            new_profile = {"id": chosen, "args": args}
            if auto_start is not None:
                new_profile["auto_start"] = bool(auto_start)
            profiles.append(new_profile)
            match_idx = len(profiles) - 1
        else:
            chosen = str(profiles[match_idx]["id"])
            profiles[match_idx]["args"] = args
            # None means preserve inheritance/previous explicit override.
            if auto_start is not None:
                profiles[match_idx]["auto_start"] = bool(auto_start)

        if not raw_app.get("multi_run", False) and profile_auto_start(
            profiles[match_idx], raw_app.get("auto_start", False)
        ):
            # Selecting Auto start on another single-run profile automatically
            # moves the setting, instead of blocking a normal UI action.
            for profile_index, profile in enumerate(profiles):
                if profile_index != match_idx:
                    profile["auto_start"] = False

        lines = original.splitlines(keepends=True)
        key_nodes = [(key, value) for key, value in node.value
                     if isinstance(key, yaml.ScalarNode)]
        existing = next(((key, value) for key, value in key_nodes
                         if key.value == "profiles"), None)
        indent = min(
            (key.start_mark.column for key, _value in key_nodes
             if key.value != "id"),
            default=node.start_mark.column,
        )
        if existing is not None:
            start = existing[0].start_mark.line
            end = existing[1].end_mark.line
        else:
            start = end = node.end_mark.line
        replacement = _profiles_block(profiles, indent)
        changed = "".join(lines[:start] + replacement + lines[end:])

        expected = deepcopy(before)
        expected["apps"][index]["profiles"] = profiles
        if yaml.safe_load(changed) != expected:
            raise ValueError("Refusing YAML update: an unrelated value would change")
        if path.read_bytes() != original_bytes:
            raise RuntimeError("Configuration changed during edit; retry to avoid overwriting changes")

        backup_dir = path.parent / ".runtime" / "config-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        shutil.copy2(path, backup_dir / f"{path.stem}-{stamp}.yaml")
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{path.name}-",
                suffix=".tmp", dir=path.parent, delete=False
            ) as handle:
                temp_name = handle.name
                handle.write(changed.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        finally:
            if temp_name is not None and os.path.exists(temp_name):
                os.unlink(temp_name)
        return dict(profiles[match_idx]), profiles
