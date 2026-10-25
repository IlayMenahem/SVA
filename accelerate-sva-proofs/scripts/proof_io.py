"""Shared integrity and JSON shape helpers; no vendor report interpretation.

`Json` is a decoded JSON object. Validators return the value they check,
narrowed to its type, and raise TypeError for a wrong JSON type or
ValueError for an invalid value.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import NoReturn

Json = dict[str, object]


def require(condition: bool, message: str) -> None:
    """Check that a condition holds.

    Args:
        condition: The condition that must hold.
        message: The error message used when it does not.

    Raises:
        ValueError: If condition is false.

    Example:
        >>> require(1 < 2, "unreachable")
        >>> require(2 < 1, "2 is not below 1")
        Traceback (most recent call last):
        ...
        ValueError: 2 is not below 1
    """
    if not condition:
        raise ValueError(message)


def digest(path: str | Path) -> str:
    """Hash a file's contents.

    Args:
        path: The file to read.

    Returns:
        The SHA-256 hex digest of the file.

    Raises:
        OSError: If the file cannot be read.
    """
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)

    return result.hexdigest()


def load_json(path: str | Path) -> object:
    """Parse a UTF-8 JSON file strictly.

    Args:
        path: The JSON file to read.

    Returns:
        The decoded value; JSON objects become `Json` dicts.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If the file is not valid UTF-8 JSON, an object repeats a
            key, or a number is NaN or Infinity.
    """
    return json.loads(
        Path(path).read_text(encoding="utf-8"),
        object_pairs_hook=_unique_keys,
        parse_constant=_invalid_constant,
    )


def write_json(path: str | Path, value: object) -> None:
    """Write a value as sorted, indented JSON to a new file.

    Args:
        path: The file to create; an existing file is never overwritten.
        value: A JSON-serializable value without NaN or Infinity.

    Raises:
        FileExistsError: If path already exists.
        OSError: If the file cannot be written.
        TypeError: If value is not JSON-serializable.
        ValueError: If value contains NaN or Infinity.
    """
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def resolve(base: str | Path, path: str | Path) -> Path:
    """Resolve a path relative to a base directory.

    Args:
        base: The directory a relative path starts from.
        path: A relative or absolute path; an absolute path ignores base.

    Returns:
        The absolute path, with `..` and existing symlinks resolved.

    Example:
        >>> resolve("/nonexistent/run", "../input.sv").as_posix()
        '/nonexistent/input.sv'
        >>> resolve("/nonexistent/run", "/elsewhere/input.sv").as_posix()
        '/elsewhere/input.sv'
    """
    return (Path(base) / path).resolve()


def contained_file(base: str | Path, name: str) -> Path:
    """Locate an existing file that must stay inside a directory.

    Args:
        base: The directory that must contain the file.
        name: The file's path relative to base.

    Returns:
        The file's resolved absolute path.

    Raises:
        ValueError: If name is empty or absolute, escapes base through `..`
            or a symlink, or is not an existing file.
    """
    require(
        bool(name) and not Path(name).is_absolute(),
        "evidence path must be relative to the run directory",
    )

    root = Path(base).resolve()
    path = resolve(root, name)
    require(
        root in path.parents and path.is_file(),
        f"missing or escaping evidence path: {name}",
    )
    return path


def json_object(value: object, label: str) -> Json:
    """Check that a decoded value is a JSON object.

    Args:
        value: The decoded value; None stands for a missing field.
        label: Names the value in the error message.

    Returns:
        The value, typed as `Json`.

    Raises:
        TypeError: If value is not an object.

    Example:
        >>> json_object({"id": "target"}, "obligation")
        {'id': 'target'}
        >>> json_object(None, "replay entry")
        Traceback (most recent call last):
        ...
        TypeError: missing or invalid replay entry
    """
    if not isinstance(value, dict):
        raise TypeError(f"missing or invalid {label}")
    return value


def text(obj: Json, key: str) -> str:
    """Read a required text field.

    Args:
        obj: The JSON object holding the field.
        key: The field's name.

    Returns:
        The field's string value.

    Raises:
        ValueError: If the field is missing, not a string, or blank.

    Example:
        >>> text({"id": "target"}, "id")
        'target'
        >>> text({"id": " "}, "id")
        Traceback (most recent call last):
        ...
        ValueError: missing text: id
    """
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing text: {key}")
    return value


def require_texts(obj: Json, *keys: str) -> None:
    """Check that required text fields are present.

    Args:
        obj: The JSON object holding the fields.
        keys: The names of fields that must hold non-blank strings.

    Raises:
        ValueError: For the first field that is missing, not a string, or
            blank.

    Example:
        >>> require_texts({"kind": "cutpoint", "description": "d"}, "kind")
        >>> require_texts({"kind": "cutpoint"}, "kind", "description")
        Traceback (most recent call last):
        ...
        ValueError: missing text: description
    """
    for key in keys:
        text(obj, key)


def finite_number(value: object, label: str) -> float:
    """Check that a decoded value is a finite number.

    Args:
        value: The decoded value.
        label: Names the value in the error message.

    Returns:
        The value, typed as a number.

    Raises:
        ValueError: If value is not an int or float, is a boolean, or is not
            finite.

    Example:
        >>> finite_number(1.5, "started_at")
        1.5
        >>> finite_number(True, "started_at")
        Traceback (most recent call last):
        ...
        ValueError: started_at must be a finite number
    """
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
    ):
        raise ValueError(f"{label} must be a finite number")
    return value


def unique_strings(value: object, label: str) -> list[str]:
    """Check that a decoded value is a list of distinct nonempty strings.

    Args:
        value: The decoded value.
        label: Names the list in error messages.

    Returns:
        The value, typed as a list of strings.

    Raises:
        TypeError: If value is not a list.
        ValueError: If an item is not a nonempty string or an item repeats.

    Example:
        >>> unique_strings(["helper", "env"], "target assumed")
        ['helper', 'env']
        >>> unique_strings(["x", "x"], "target assumed")
        Traceback (most recent call last):
        ...
        ValueError: duplicate entry in target assumed: ['x']
    """
    if not isinstance(value, list):
        raise TypeError(f"{label} must be a list")

    strings = [item for item in value if isinstance(item, str) and item]
    require(len(strings) == len(value), f"{label} must hold nonempty strings")

    repeated = _duplicates(strings)
    require(not repeated, f"duplicate entry in {label}: {repeated}")
    return strings


def indexed(value: object, label: str) -> dict[str, Json]:
    """Key a list of JSON objects by their "id" fields.

    Args:
        value: The decoded value, expected to be a list of objects.
        label: Names the entries in error messages.

    Returns:
        The objects keyed by their "id" text, in list order.

    Raises:
        TypeError: If value is not a list or an entry is not an object.
        ValueError: If an entry lacks a non-blank "id" or two entries share
            one.

    Example:
        >>> indexed([{"id": "a"}, {"id": "b", "kind": "cover"}], "property")
        {'a': {'id': 'a'}, 'b': {'id': 'b', 'kind': 'cover'}}
        >>> indexed([{"id": "a"}, {"id": "a"}], "property")
        Traceback (most recent call last):
        ...
        ValueError: duplicate property ID: ['a']
    """
    if not isinstance(value, list):
        raise TypeError(f"{label} entries must be a list")

    entries = [json_object(item, f"{label} entry") for item in value]
    names = [text(entry, "id") for entry in entries]

    repeated = _duplicates(names)
    require(not repeated, f"duplicate {label} ID: {repeated}")
    return dict(zip(names, entries))


def _duplicates(items: Iterable[str]) -> list[str]:
    """Find repeated strings.

    Args:
        items: The strings to scan.

    Returns:
        Each string that occurs more than once, sorted.

    Example:
        >>> _duplicates(["b", "a", "b", "c", "a"])
        ['a', 'b']
    """
    return sorted(item for item, count in Counter(items).items() if count > 1)


def _unique_keys(pairs: list[tuple[str, object]]) -> Json:
    """Build a JSON object, rejecting repeated keys.

    Args:
        pairs: The object's key-value pairs in file order.

    Returns:
        The object as a dict.

    Raises:
        ValueError: If a key occurs more than once.

    Example:
        >>> _unique_keys([("a", 1), ("b", 2)])
        {'a': 1, 'b': 2}
        >>> _unique_keys([("a", 1), ("a", 2)])
        Traceback (most recent call last):
        ...
        ValueError: duplicate JSON key: ['a']
    """
    repeated = _duplicates(key for key, _ in pairs)
    require(not repeated, f"duplicate JSON key: {repeated}")
    return dict(pairs)


def _invalid_constant(value: str) -> NoReturn:
    """Reject the non-standard JSON constants NaN, Infinity, and -Infinity.

    Args:
        value: The constant as written in the file.

    Raises:
        ValueError: Always.

    Example:
        >>> _invalid_constant("NaN")
        Traceback (most recent call last):
        ...
        ValueError: invalid JSON number: NaN
    """
    raise ValueError(f"invalid JSON number: {value}")
