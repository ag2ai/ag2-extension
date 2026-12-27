# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import hashlib
import json
import os
from collections.abc import Mapping
from typing import Any

from ag2.annotations import Variable


def _canonicalize(value: Any) -> Any:
    if isinstance(value, Variable):
        has_default = value.default is not Ellipsis
        return {
            "__variable__": value.name,
            "has_default": has_default,
            "default": _canonicalize(value.default) if has_default else None,
            "has_factory": value.default_factory is not Ellipsis,
        }
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if isinstance(value, Mapping):
        return {str(k): _canonicalize(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def config_digest(values: Mapping[str, Any]) -> str:
    """Return a deterministic SHA-256 hex digest for a backend config mapping."""
    encoded = json.dumps(_canonicalize(values), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:32]
