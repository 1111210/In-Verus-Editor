"""插件参数契约：清单参数模型、解析、默认值检查与运行时转换。"""

from __future__ import annotations

import keyword
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional, Sequence

import config

from .errors import PluginError, STAGE_MANIFEST, STAGE_PARAMETERS

if TYPE_CHECKING:
    from .manifest import FunctionSpec


_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(
    r"^[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?$"
)


@dataclass(frozen=True)
class ParamOption:
    value: Any
    label: str


@dataclass(frozen=True)
class ParamSpec:
    name: str
    label: str
    type: str
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    options: Sequence[ParamOption] = ()
    default: Any = None
    has_default: bool = False


def _manifest_error(message: str, details: str = "") -> PluginError:
    return PluginError(STAGE_MANIFEST, message, details)


def _error(message: str, details: str = "") -> PluginError:
    return PluginError(STAGE_PARAMETERS, message, details)


def _is_int(value: Any) -> bool:
    return config.strict_int(value) is not None


def _check_keys(
    data: Mapping[str, Any], required: set[str], optional: set[str], prefix: str
) -> None:
    missing = sorted(required - set(data))
    if missing:
        raise _manifest_error(f"{prefix}缺少字段：{', '.join(missing)}。")
    unknown = sorted(set(data) - required - optional)
    if unknown:
        raise _manifest_error(f"{prefix}包含未识别字段：{', '.join(unknown)}。")


def _text(value: Any, prefix: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _manifest_error(f"{prefix}必须是非空字符串。")
    return value


def _scalar_key(value: Any) -> tuple[str, Any]:
    if value is None:
        return ("null", None)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return (type(value).__name__, value)
    return ("str", value)


def _is_scalar(value: Any) -> bool:
    if value is None or isinstance(value, (str, bool)):
        return True
    return config.finite_number(value) is not None


def _default_matches(spec: ParamSpec, value: Any) -> bool:
    if spec.type == "int":
        if not _is_int(value):
            return False
        return (spec.minimum is None or value >= spec.minimum) and (
            spec.maximum is None or value <= spec.maximum
        )
    if spec.type == "float":
        number = config.finite_number(value)
        return (
            number is not None
            and (spec.minimum is None or number >= spec.minimum)
            and (spec.maximum is None or number <= spec.maximum)
        )
    if spec.type == "string":
        return (
            isinstance(value, str)
            and (spec.min_length is None or len(value) >= spec.min_length)
            and (spec.max_length is None or len(value) <= spec.max_length)
        )
    if spec.type == "choice":
        key = _scalar_key(value)
        return any(_scalar_key(option.value) == key for option in spec.options)
    return False


def _parse_param(raw: Any, function_prefix: str) -> ParamSpec:
    if not isinstance(raw, Mapping):
        raise _manifest_error(f"{function_prefix}的 params 项必须是对象。")
    kind = raw.get("type")
    if kind not in ("int", "float", "string", "choice"):
        raise _manifest_error(
            f"{function_prefix}的参数 type 只能是 int、float、string 或 choice。"
        )

    if kind in ("int", "float"):
        allowed = {"name", "label", "type", "min", "max", "default"}
        _check_keys(
            raw, {"name", "label", "type"}, allowed, f"{function_prefix} 参数"
        )
    elif kind == "string":
        allowed = {"name", "label", "type", "min_length", "max_length", "default"}
        _check_keys(
            raw, {"name", "label", "type"}, allowed, f"{function_prefix} 参数"
        )
    else:
        allowed = {"name", "label", "type", "options", "default"}
        _check_keys(
            raw,
            {"name", "label", "type", "options"},
            allowed,
            f"{function_prefix} 参数",
        )

    name = _text(raw.get("name"), f"{function_prefix} 参数 name ")
    label = _text(raw.get("label"), f"{function_prefix} 参数 label ")
    if not name.isidentifier() or keyword.iskeyword(name) or name == "chart":
        raise _manifest_error(f"{function_prefix} 参数名 {name!r} 不能作为自定义参数名。")

    options: tuple[ParamOption, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    if kind in ("int", "float"):
        if kind == "int":
            for key in ("min", "max"):
                if key in raw and not _is_int(raw[key]):
                    raise _manifest_error(
                        f"{function_prefix}.{name} 的 {key} 必须是整数。"
                    )
        else:
            for key in ("min", "max"):
                if key in raw and config.finite_number(raw[key]) is None:
                    raise _manifest_error(
                        f"{function_prefix}.{name} 的 {key} 必须是有限数值。"
                    )
        raw_min = raw.get("min")
        raw_max = raw.get("max")
        minimum = None if raw_min is None else float(raw_min)
        maximum = None if raw_max is None else float(raw_max)
        if minimum is not None and maximum is not None and minimum > maximum:
            raise _manifest_error(f"{function_prefix}.{name} 的 min 不能大于 max。")
    elif kind == "string":
        for key in ("min_length", "max_length"):
            if key in raw and (not _is_int(raw[key]) or raw[key] < 0):
                raise _manifest_error(
                    f"{function_prefix}.{name} 的 {key} 必须是非负整数。"
                )
        min_length = raw.get("min_length")
        max_length = raw.get("max_length")
        if (
            min_length is not None
            and max_length is not None
            and min_length > max_length
        ):
            raise _manifest_error(
                f"{function_prefix}.{name} 的 min_length 不能大于 max_length。"
            )
    else:
        raw_options = raw.get("options")
        if not isinstance(raw_options, list) or not raw_options:
            raise _manifest_error(f"{function_prefix}.{name} 的 options 必须是非空数组。")
        parsed_options = []
        seen_values = set()
        for option_index, option in enumerate(raw_options):
            prefix = f"{function_prefix}.{name}.options[{option_index}]"
            if not isinstance(option, Mapping):
                raise _manifest_error(f"{prefix} 必须是对象。")
            _check_keys(option, {"value", "label"}, set(), prefix)
            value = option.get("value")
            if not _is_scalar(value):
                raise _manifest_error(
                    f"{prefix}.value 只能是字符串、数值、布尔值或空值。"
                )
            key = _scalar_key(value)
            if key in seen_values:
                raise _manifest_error(f"{prefix}.value 与前面的选项重复。")
            seen_values.add(key)
            parsed_options.append(
                ParamOption(value, _text(option.get("label"), f"{prefix}.label "))
            )
        options = tuple(parsed_options)

    spec = ParamSpec(
        name=name,
        label=label,
        type=kind,
        minimum=minimum,
        maximum=maximum,
        min_length=min_length,
        max_length=max_length,
        options=options,
    )
    if "default" in raw:
        default = raw["default"]
        if kind == "float" and config.finite_number(default) is not None:
            default = float(default)
        if not _default_matches(spec, default):
            raise _manifest_error(
                f"{function_prefix}.{name} 的 default 不符合参数类型或取值范围。"
            )
        spec = ParamSpec(
            name=spec.name,
            label=spec.label,
            type=spec.type,
            minimum=spec.minimum,
            maximum=spec.maximum,
            min_length=spec.min_length,
            max_length=spec.max_length,
            options=spec.options,
            default=default,
            has_default=True,
        )
    return spec


def _field(spec: ParamSpec) -> str:
    return f"{spec.label}（{spec.name}）"


def _parse_int(spec: ParamSpec, text: Any) -> int:
    if not isinstance(text, str):
        raise _error(f"{_field(spec)}必须是整数字符串。")
    stripped = text.strip()
    if not _INT_RE.fullmatch(stripped):
        raise _error(f"{_field(spec)}不是有效整数：{text!r}。")
    try:
        value = int(stripped)
    except (ValueError, OverflowError) as exc:
        raise _error(f"{_field(spec)}不是有效整数：{text!r}。", str(exc)) from exc
    if spec.minimum is not None and value < spec.minimum:
        raise _error(f"{_field(spec)}不能小于 {spec.minimum:g}。")
    if spec.maximum is not None and value > spec.maximum:
        raise _error(f"{_field(spec)}不能大于 {spec.maximum:g}。")
    return value


def _parse_float(spec: ParamSpec, text: Any) -> float:
    if not isinstance(text, str):
        raise _error(f"{_field(spec)}必须是数值字符串。")
    stripped = text.strip()
    if not _FLOAT_RE.fullmatch(stripped):
        raise _error(f"{_field(spec)}不是有效数值：{text!r}。")
    try:
        value = float(stripped)
    except (ValueError, OverflowError) as exc:
        raise _error(f"{_field(spec)}不是有效数值：{text!r}。", str(exc)) from exc
    if config.finite_number(value) is None:
        raise _error(f"{_field(spec)}必须是有限数值。")
    if spec.minimum is not None and value < spec.minimum:
        raise _error(f"{_field(spec)}不能小于 {spec.minimum:g}。")
    if spec.maximum is not None and value > spec.maximum:
        raise _error(f"{_field(spec)}不能大于 {spec.maximum:g}。")
    return value


def _parse_string(spec: ParamSpec, text: Any) -> str:
    if not isinstance(text, str):
        raise _error(f"{_field(spec)}必须是字符串。")
    if spec.min_length is not None and len(text) < spec.min_length:
        raise _error(f"{_field(spec)}至少需要 {spec.min_length} 个字符。")
    if spec.max_length is not None and len(text) > spec.max_length:
        raise _error(f"{_field(spec)}不能超过 {spec.max_length} 个字符。")
    return text


def _parse_choice(spec: ParamSpec, raw: Any) -> Any:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise _error(f"{_field(spec)}必须选择一个列表项。")
    if raw < 0 or raw >= len(spec.options):
        raise _error(f"{_field(spec)}没有选择有效的列表项。")
    return spec.options[raw].value


def coerce_parameters(
    function: FunctionSpec, raw_values: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """把对话框原文 / 选项下标转换为传给插件的参数。

    自由输入只解析十进制整数、普通浮点写法和原样字符串；不执行表达式。
    缺失参数有默认值时使用清单中的默认值，否则抛出 ``PluginError``。
    """

    raw = {} if raw_values is None else raw_values
    if not isinstance(raw, Mapping):
        raise _error("参数集合必须是对象。")
    known = {spec.name for spec in function.params}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise _error(f"包含未声明的参数：{', '.join(map(str, unknown))}。")

    result: Dict[str, Any] = {}
    for spec in function.params:
        if spec.name not in raw:
            if spec.has_default:
                result[spec.name] = spec.default
                continue
            raise _error(f"缺少参数：{_field(spec)}。")
        value = raw[spec.name]
        if spec.type == "int":
            result[spec.name] = _parse_int(spec, value)
        elif spec.type == "float":
            result[spec.name] = _parse_float(spec, value)
        elif spec.type == "string":
            result[spec.name] = _parse_string(spec, value)
        else:
            result[spec.name] = _parse_choice(spec, value)
    return result
