# In Verus Editor 插件接口说明

插件接口版本与清单版本均为 `1`。

## 1. 清单 `plugin.json`

`plugin.json` 是 UTF-8 JSON 对象；清单及其嵌套的 `functions`、`selection`、`params` 与 `options` 对象只接受下文列出的字段。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `manifest_version` | 整数，必须为 `1` | 清单格式版本 |
| `api_version` | 整数，必须为 `1` | 插件接口版本 |
| `id` | 非空字符串 | 插件标识；以 ASCII 字母或数字开头，只含 ASCII 字母、数字、`_`、`.`、`-`；不能与其他插件重复 |
| `name` | 非空字符串 | 插件菜单显示名称 |
| `version` | 非空字符串 | 插件版本号 |
| `author` | 字符串，可省略 | 作者 |
| `entry` | 非空字符串，可省略 | 入口文件路径，默认 `main.py`；解析后必须位于插件目录内且文件存在 |
| `functions` | 非空数组 | 插件提供的函数；只有一个函数时直接显示为菜单项，否则收进插件子菜单 |

`functions` 的每一项：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `id` | 非空字符串 | 函数标识；以 ASCII 字母或数字开头，只含 ASCII 字母、数字、`_`、`.`、`-`；同一插件内不能重复 |
| `label` | 非空字符串 | 菜单与参数对话框显示的函数名 |
| `handler` | 非空字符串 | 入口模块中的处理函数名；合法 Python 标识符，不能是关键字或 `chart` |
| `selection` | 对象，可省略 | `{"min": 最小选中数, "max": 最大选中数}`；`min` 为非负整数，默认 `0`；`max` 为不小于 `min` 的整数，省略表示不限 |
| `params` | 数组，可省略 | 自定义参数，数组顺序即对话框中的排列顺序 |

`params` 每一项的公共字段：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `name` | 非空字符串 | Python 参数名；合法标识符，不能是关键字或 `chart`；同一函数内不能重复 |
| `label` | 非空字符串 | 界面标签 |
| `type` | 字符串 | `int`、`float`、`string`、`choice` 之一 |
| `default` | 与 `type` 对应的值，可省略 | 默认值；必须符合该类型的取值范围 |

各类型的额外字段与输入：

| `type` | 输入方式 | 额外字段 | 输入限制 |
| --- | --- | --- | --- |
| `int` | 文本输入 | `min`、`max` 为整数上下界，可省略，`min` 不得大于 `max` | 十进制整数，不接受小数、`NaN` 或表达式 |
| `float` | 文本输入 | `min`、`max` 为有限数值上下界，可省略，`min` 不得大于 `max` | 十进制或科学计数法有限数值，不接受 `NaN`、无穷大、下划线或表达式 |
| `string` | 文本输入 | `min_length`、`max_length` 为非负整数，可省略，`min_length` 不得大于 `max_length` | 原样字符串，不裁剪空白 |
| `choice` | 下拉选择 | `options` 为非空数组，每项为 `{"value": ..., "label": ...}` | `value` 只能是字符串、有限数值、布尔值或 `null`，按类型与值区分且不能重复；`label` 为非空字符串 |

## 2. 处理函数

```python
def handler(chart, **params):
    return {"chart": {...}, "remove": [...], "add": [...]}
```

第一个位置参数固定为 `chart`，其余参数按清单中的 `params[].name` 以关键字传入。处理函数返回 `changes` JSON 对象；省略的顶层字段表示不改动对应内容。

## 3. `chart` 快照

`chart` 是当前谱面的独立副本，按普通字典读取：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `api_version` | 整数 | 接口版本，为 `1` |
| `grid_division` | 正整数 | 编辑器时间网格的分母（右上角 `1/4` 对应 `4`）；只读 |
| `metadata` | 对象 | `title`、`artist`、`difficulty_name`、`difficulty_level`、`author`、`audio_file`，均为字符串 |
| `timing` | 对象 | `offset_ms`（有限数值）与 `bpm` 变化表 |
| `speed_groups` | 数组 | 每项含整数 `id`、字符串 `name`、`segments` 流速变化表 |
| `lane_changes` | 数组 | 每项含 `type`、`start_beat`、`end_beat` |
| `selected` | 数组 | 选中的物件 |
| `unselected` | 数组 | 未选中的物件 |

`selected` 与 `unselected` 按判定时刻、结束时刻、ID 排序，合起来是不重不漏的全部物件。`timing.bpm` 每项为 `{"beat": 数值, "bpm": 大于 0 且不超过 100000000 的有限数值, "beats_per_bar": 非负整数}`；`speed_groups[].segments` 每项为 `{"beat": 数值, "multiplier": 有限数值}`；`lane_changes` 每项为 `{"type": "fade_in" 或 "fade_out", "start_beat": 数值, "end_beat": 数值}`。速度组不含成员表，物件归属由物件的 `group` 决定。`grid_division` 来自全局编辑器设置，不属于谱面，也不能通过 `changes` 修改。

物件用 `kind` 区分，公共字段是 `kind`、`id`（字符串）、`group`（整数，速度组 ID）。不同种类只带适用字段：

| `kind` | 含义 | 字段 |
| --- | --- | --- |
| `lane` | 6K 按键、长按、多轨或多轨长按 | `beat_start`、`beat_end`、`lane_start`、`lane_end` |
| `region` | 空域 | `beat_start`、`beat_end`、`left`、`right` |
| `forbidden` | 禁区 | `beat_start`、`beat_end`、`left`、`right` |
| `slide` | 鼠标滑键 | `beat`、`x_start`、`x_end` |

拍点和横向位置均为有限数值。`lane_start`、`lane_end` 取 `0`、`1`、`1.5`、`2`、`2.5`、`3`、`3.5`、`4`、`5`。`left`、`right` 是 `{"start": 数值, "end": 数值, "ease": "linear" | "ease_in" | "ease_out"}`。

`chart` 还提供查询方法：

```python
x_left, x_right = chart.region_range(region_or_id, beat)
```

`region_or_id` 是快照中的空域或禁区字典，或其 ID。方法按边界与缓动返回指定拍点排序后的 `(左侧, 右侧)`；拍点超出空域存在时间时夹到首尾边界。未知 ID、其他种类的物件或非有限拍点会抛出异常。

## 4. 返回的 `changes`

处理函数返回 JSON 对象，顶层只允许以下可选字段：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `chart` | 对象 | 谱面级数据；省略表示不变 |
| `remove` | 字符串数组 | 要删除的已有物件 ID；来自快照的 `selected` 或 `unselected`，不得重复，不得引用不存在的物件或本次新增物件 |
| `add` | 数组 | 要新增的物件；每项可带 `id`，该值会被忽略并由宿主分配新 ID |

`grid_division` 是编辑器只读数据，出现在顶层或 `chart` 中均会被拒绝。

### `chart`

`chart` 只允许以下字段，均可省略：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `metadata` | 对象 | 局部修改，只写要修改的字段 |
| `timing` | 对象 | 完整时间轴；提供时整段替换 |
| `speed_groups` | 数组 | 完整速度组列表；提供时整段替换 |
| `lane_changes` | 数组 | 完整轨道数改变事件列表；提供时整段替换 |

`metadata` 可写字段为 `title`、`artist`、`difficulty_name`、`difficulty_level`、`author`、`audio_file`，值均为字符串。`audio_file` 为空表示不使用音频；非空时，绝对路径直接检查，相对路径依次在谱面目录、当前工作目录、谱面目录的 `audio/` 子目录（仅取文件名）中查找；文件必须存在、可打开且非空。

`timing` 格式：

```json
{
  "offset_ms": 0.0,
  "bpm": [
    { "beat": 0.0, "bpm": 120.0, "beats_per_bar": 4 }
  ]
}
```

`offset_ms` 为有限数值。`bpm` 非空，每项恰好包含 `beat`、`bpm`、`beats_per_bar`：`beat` 为大于等于 `0` 的有限数值，`bpm` 大于 `0` 且不超过 `100000000`，`beats_per_bar` 为非负整数。记录必须从第 `0` 拍开始，同一拍点的取值必须一致。

`speed_groups` 每项恰好包含 `id`、`name`、`segments`：

```json
{
  "id": 0,
  "name": "默认组",
  "segments": [
    { "beat": 0.0, "multiplier": 1.0 }
  ]
}
```

`id` 为唯一的非负整数，必须包含默认组 `0`。`name` 为字符串。`segments` 非空，每项恰好包含 `beat`、`multiplier`：`beat` 为大于等于 `0` 的有限数值，`multiplier` 为有限数值（可为 `0` 或负数）。记录必须从第 `0` 拍开始，同一拍点的取值必须一致。物件的 `group` 必须指向最终速度组中的 `id`，删除组或更改组 ID 时须同步修改引用它的物件。成员表不属于接口字段，由宿主按最终物件的 `group` 重建。

`lane_changes` 可为空数组，每项恰好包含 `type`、`start_beat`、`end_beat`。`type` 为 `fade_in` 或 `fade_out`；起止拍为有限数值（可为负数）且结束拍大于开始拍。按时间排序后事件不能重叠，第一个事件必须是淡入，之后淡入与淡出交替；相邻事件可以共享端点。

### `add`

`add` 每项必须包含 `kind`、`group` 及该种类的全部适用字段，不能带其他字段（`id` 除外）：

| `kind` | 必填字段 |
| --- | --- |
| `lane` | `beat_start`、`beat_end`、`lane_start`、`lane_end` |
| `region` | `beat_start`、`beat_end`、`left`、`right` |
| `forbidden` | `beat_start`、`beat_end`、`left`、`right` |
| `slide` | `beat`、`x_start`、`x_end` |

`group` 必须是最终 `speed_groups` 中存在的整数 ID。`lane` 的 `beat_end` 不小于 `beat_start`、`lane_end` 不小于 `lane_start`，轨道位置取 `0`、`1`、`1.5`、`2`、`2.5`、`3`、`3.5`、`4`、`5`。`region`、`forbidden` 的 `beat_end` 不小于 `beat_start`，`left`、`right` 各为恰好包含 `start`、`end`、`ease` 的边界对象。`slide` 的 `beat`、`x_start`、`x_end` 为有限数值。所有数值字段都不接受布尔值、`NaN` 或无穷大。

## 5. 示例插件：空域转滑键

函数 `convert` 的处理函数为 `convert_regions_to_slides`，菜单名为「将所选空域转为滑键…」，`selection.min` 为 `1`，将选中的空域转换为滑键。

| 参数 | 界面标签 | 类型 | 默认值 | 取值 |
| --- | --- | --- | --- | --- |
| `direction` | 滑键方向 | `choice` | `auto` | `left`、`right`、`auto` |

| `direction` | 界面标签 | 含义 |
| --- | --- | --- |
| `left` | 左起交替 | 时间最早的滑键从左到右，全部滑键按时间顺序左右交替 |
| `right` | 右起交替 | 时间最早的滑键从右到左，全部滑键按时间顺序左右交替 |
| `auto` | 自动 | 每个空域按起点与终点的边界中心判断：中心不向左移时从左到右，向左移时从右到左 |
