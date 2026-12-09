# 赛季 Boss 名单导入字段说明

管理端接口前缀：`/api/admin/season-bosses`

## 1. 字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `season_id` | int | 导入时必填 | 赛季 ID；S16=2，S17=4 |
| `canonical_name` | string(64) | 是 | 规范 Boss 名；同一赛季内唯一 |
| `aliases` | string[] / 分隔字符串 | 否 | 别名、原始写法；支持 JSON 数组，或 `,` `，` `;` `；` `|` 分隔 |
| `status` | `draft` / `confirmed` / `disabled` | 否 | 默认 `draft`；只有 `confirmed` 参与匹配 |
| `alias_of` | string(64) | 否 | 本行是别名时，指向同赛季已存在的规范名；为空表示自身为规范名 |
| `is_high_cost` | boolean | 否 | 高消耗建议；需配合 `high_cost_status=confirmed` 才生效 |
| `high_cost_status` | `draft` / `confirmed` / `disabled` | 否 | 高消耗标记的确认状态；数据统计候选默认 `draft` |
| `confirmed_by` | string(64) | 否 | 确认人；`status=confirmed` 未填时默认 `admin` |
| `confirmed_at` | datetime | 否 | 确认时间；确认时自动写入，导入时可留空 |
| `note` | string(255) | 否 | 备注；自动提取时写入来源周/层 |

## 2. 状态规则

- `draft`：只做预览提示。匹配不到 confirmed 记录时，`boss_match_note` 会写“草稿候选：xxx（待确认）”。
- `confirmed`：参与实际匹配；`is_active=false` 也不参与。
- `disabled`：保留记录但不参与匹配。

## 3. 接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/season-bosses?season_id=4&status=draft&keyword=优` | 查询名单，返回出现过的赛季/周/层 |
| POST | `/season-bosses` | 新增单条 |
| PUT | `/season-bosses/{id}` | 修改单条（含确认/禁用） |
| DELETE | `/season-bosses/{id}` | 删除单条；仍有别名指向时拒绝 |
| POST | `/season-bosses/batch-confirm` | 批量确认：`{ids:[...]}` 或 `{season_id:4}` |
| POST | `/season-bosses/import` | 批量导入/更新 |
| GET | `/season-bosses/match-preview?name=优子&season_id=4` | 预览匹配结果与草稿候选 |
| GET | `/season-bosses/field-spec` | 返回本字段说明的机器可读版 |

## 4. 导入示例

```json
{
  "season_id": 4,
  "default_status": "draft",
  "overwrite_confirmed": false,
  "rows": [
    {
      "canonical_name": "优子",
      "aliases": ["优子（未翻车队伍速2）"],
      "is_high_cost": true,
      "note": "来源：S17-W46 L66,69; S17-W48 L69,70; S17-W49 L66,68"
    },
    {
      "canonical_name": "残心 优子",
      "aliases": ["残心 优子"],
      "alias_of": "残心优子",
      "is_high_cost": false
    }
  ]
}
```

## 5. 与高消耗名单的关系

- `season_boss.is_high_cost=true` 且 `high_cost_status=confirmed` 时，才按高消耗 Boss 处理。
- 数据统计候选写回时保持 `high_cost_status=draft`，只做提示，不参与匹配。
- 若同一赛季已有 confirmed 的 `season_boss` 记录，会覆盖旧 `high_cost_boss` 表的同名标记。
- 没有 confirmed 赛季记录时，继续使用旧 `high_cost_boss` 表兜底。

## 6. 高消耗候选接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/admin/high-cost-candidates?abs_threshold=10&ratio_threshold=0.5` | 统计每个 Boss 的出现次数、层数范围、平均/最高丢符、超出幅度和候选标记 |
| POST | `/api/admin/high-cost-candidates/refresh` | 重新计算并写回 `is_high_cost`；`high_cost_status` 保持 `draft` |

候选规则：

- 只统计 `times>0` 的已到达层；
- 排除当轮最高层；
- 同层其它 Boss 的丢符均值作为基线；
- 丢符数 ≥10，且（高于基线 50% 或绝对高出 ≥10）算候选；
- 候选只给建议，不自动确认。
