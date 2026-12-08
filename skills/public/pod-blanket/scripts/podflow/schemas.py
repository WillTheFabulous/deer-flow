"""阶段输出的 JSON Schema 校验（公共外壳 + 各阶段 result）。"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator

from .paths import SCHEMAS_DIR


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _validator(name: str) -> Draft202012Validator:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def result_schema_name(stage: str) -> str:
    return f"{stage}.result"


def _errors(name: str, obj: Any, prefix: str) -> list[str]:
    errors = sorted(
        _validator(name).iter_errors(obj), key=lambda e: list(e.absolute_path)
    )
    out = []
    for err in errors[:12]:
        path = "/".join(str(p) for p in err.absolute_path)
        out.append(f"{prefix}{('/' + path) if path else ''}: {err.message[:300]}")
    return out


def validate_envelope(obj: Any) -> list[str]:
    return _errors("envelope", obj, "$")


def validate_result(stage: str, result: Any) -> list[str]:
    return _errors(result_schema_name(stage), result, "$.result")


def _accepts_null(schema: Any) -> bool:
    """这一层 schema 认不认 null：类型里有 null、枚举里有 null、oneOf / anyOf 有一项认，或者什么限制都没写。"""
    if not isinstance(schema, dict):
        return True
    kinds = schema.get("type")
    if kinds is not None:
        return kinds == "null" or (isinstance(kinds, list) and "null" in kinds)
    if "enum" in schema:
        return None in schema["enum"]
    if "const" in schema:
        return schema["const"] is None
    options = [*(schema.get("oneOf") or []), *(schema.get("anyOf") or [])]
    if options:
        return any(_accepts_null(s) for s in options)
    return True


def _drop_nulls(schema: Any, value: Any, path: str, dropped: list[str]) -> None:
    if not isinstance(schema, dict):
        return
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        for key in list(value):
            sub = props.get(key)
            if sub is None:
                continue
            here = f"{path}/{key}" if path else key
            if value[key] is None:
                if key not in required and not _accepts_null(sub):
                    del value[key]
                    dropped.append(here)
                continue
            _drop_nulls(sub, value[key], here, dropped)
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            _drop_nulls(schema["items"], item, f"{path}/{index}", dropped)


def drop_optional_nulls(stage: str, result: Any) -> list[str]:
    """result 里可选、schema 又不认 null 的字段写成了 null：就地去掉（等于没写），返回去掉的路径。

    2026-11-17 / 18 上游高峰时 gpt-6.1-sol 把没用上的可选字段一律写 null（P05 的 unit_id / unchanged / axis…），
    校验会为它们退回重答；必填字段写成 null 的照旧报错。
    """
    dropped: list[str] = []
    _drop_nulls(load_schema(result_schema_name(stage)), result, "", dropped)
    return dropped


def schema_text(stage: str) -> str:
    return json.dumps(
        load_schema(result_schema_name(stage)), ensure_ascii=False, indent=1
    )
