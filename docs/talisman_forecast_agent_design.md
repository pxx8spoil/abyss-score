# 符数推断 Agent 设计方案（定稿 v1.0）

> 状态：定稿，仅设计，不含业务代码实现 ｜ 适用系统：深渊成绩管理
>
> 设计原则：**逐层伤害与资源分配负责"算"，Qwen 负责"解释"，护栏负责"拦"**。
> 本文已按新口径整体重写，不再保留旧的"预测 Boss + 回归总符数"算法。

---

## 0. 结论先行

1. **输入只需要每周属性**。参战人数默认 100、每人 1 张符、每人每周 5 次失败机会，其他参数都有默认值，可在高级选项里改；目标是尽量用满 4 次、留 1 次不用。
2. **不预测 Boss**。只逐层回答：满员打一次能打掉多少血、一次能不能打完、要补多少符、改打 1.5/2 次是否更划算、预计耗时多少。
3. **核心是一个逐层资源分配模型**，不是回归一个总符数。每层生成 1 次 / 1.5 次 / 2 次三种方案，再用动态规划在"全周累计符数 ≤ `N`（默认 100）、额外失败次数 ≤ 5、总耗时 + 最后进场预留 ≤ 60 分钟"的约束下，按"最高层 → 失败次数贴近 4 → 总耗时 → 总符数"求解。1.5 次与 2 次同为 5 分钟：相对 2 次省失败次数，相对 1 次省符，但不省时间。
4. **参照数据按优先级取**：当前赛季同属性 → 当前赛季同属性等级 → 其他赛季同属性 → 其他赛季同属性等级 → 全局兜底；每个赛季前 3 次记录不参与参考。
5. **属性强度按赛季 delta 表维护**：每赛季一条，S17 = +10%，后台可增改并留痕；缺失时按"上一赛季 delta → 0"退化；只作用于其他赛季的参照数据，当前赛季数据视为已包含当前强度。
6. **Boss 只做名单识别，不做预测**：自定义高消耗名单 + 赛季 Boss 名单；每周录入后做别名/简称/错字匹配，高消耗命中用保守伤害，未识别则走先验并提示。
7. **Qwen 只做解释**：解释为什么这样分配符和次数、提醒高消耗/未识别 Boss、提示样本不足；不参与任何数值计算，也不能修改数值。
8. **配置已落地并验证**：第三方 OpenAI 兼容网关、`QWEN_BASE_URL` / `QWEN_API_KEY` 走 `.env`，已验证 `/models` 和 `/chat/completions` 可用；Key 不进入文档和仓库。

---

## 1. 业务口径与目标

### 1.1 输入与默认值

| 输入 | 默认值 | 说明 |
| --- | --- | --- |
| 本周属性 | 必填 | 如「风系」「雷系」「愈战愈勇」「忍术」「武器」「同舟共济」 |
| 参战人数 | 100 | 每人打一次视为一个完整轮次 |
| 每人符数 | 1 | **硬约束**：每人每周只有 1 张，全周合计最多 `N` 张（默认 100），不能多张 |
| 每人失败机会 | 5 | 失败次数硬上限 5 次/人；目标是用满 4 次、保留 1 次余量 |
| 单次耗时 | 2.5 分钟 | 只有超过 `high_layer_start`（默认 60）的层，1 次才按 2.5 分钟；56–60 层按普通单层耗时（默认 1 分钟）；1.5/2 次都按 5 分钟计 |
| 最后进场预留 | 2.5 分钟 | 默认沿用 1 次耗时；累计耗时 + 预留时间必须 ≤ 60 分钟 |
| 属性强度修正 | S17 = +10% | 按赛季维护的 delta 表；可在后台增改，历史留痕；缺失时有退化规则 |
| 目标轮次 | 当前活跃赛季的当前轮 | 决定层配置继承关系；通常不需要用户选 |

用户界面只暴露"属性"一个必填项，其余放在"高级选项"折叠区，避免每次预测都要填一堆参数。

### 1.2 属性分级与参照优先级

属性先规范化，再按分值分级。**1 个 top1 = 3 分，1 个 top2 = 1 分，其它属性 0 分**；游戏规则一队最多 3 个属性，分值上限 7（2 top1 + 1 top2）。

| 等级 | 分值区间 | 典型组合 |
| --- | --- | --- |
| `SS+` | ≥ 6 | 2 个 top1；2 top1 + 1 top2 |
| `SS` | 5 | 1 top1 + 2 top2 |
| `S` | 4 | 1 top1 + 1 top2 |
| `A` | 3 | 1 top1；3 个 top2 |
| `B` | 2 | 2 个 top2 |
| `C` | 1 | 1 个 top2 |
| `D` | 0 | 只有其它属性或未识别（兜底） |

判定按 `score = top1_count × top1_score + top2_count × top2_score` 落在哪个 `score_min ~ score_max` 区间，不穷举组合，因此 2 top1 + 2 top2（8 分，超出游戏上限）也会归入 SS+。分值权重、区间、档位名和 rank 均存于 `attribute_tier_config`，属性配置页可改。旧配置里的 top0~top5/other 会在读取时自动迁移为新名称，幂等并写入配置变更日志。

两套命名对照：旧方案 `top1 ≈ SS`，`top2 ≈ S~C`（按分值落档），`other ≈ D`，不是严格一一对应。试算接口始终同时返回 `level_legacy` 与 `level_scored`，页面并列展示。

规范化规则：

- 去首尾空格、统一全半角；
- 常见别名归一：`雷 → 雷系`、`风 → 风系`、`水 → 水系`、`火 → 火系`；
- `愈战愈勇`、`忍术`、`武器`、`同舟共济` 保持原名；
- `风系强化`、`风系·强化`、`风系强化版` 等价于 `风系`，其它同系后缀同理；
- 旧规则“3 个及以上 top2 折算 top1”保留开关（`fold_top2_enabled`）但默认关闭，只作用于旧方案（三档 top1/top2/other）；分值制下 3 个 top2 自然等于 3 分，归 A，与 1 个 top1 同档；
- 属性最多 3 个；超过时不静默截断，返回 `overflow=true` 与“检测到 N 个属性，超出上限 3 个”，前端提示并阻止提交；
- 无法识别时，分值制归为 `D`，旧方案归为 `other`；置信度降级，不阻断预测。

参照样本按以下顺序取，前一级不够再补下一级：

| 优先级 | 范围 | 说明 |
| --- | --- | --- |
| 1 | 当前赛季 + 同属性 | 最可信 |
| 2 | 当前赛季 + 同属性等级 | 如本周风系，参考本赛季其他 top2 |
| 3 | 其他赛季 + 同属性 | 跨赛季但属性一致 |
| 4 | 其他赛季 + 同属性等级 | 跨赛季且同等级 |
| 5 | 全局兜底 | 仅在前四级都不足时使用 |

**每个赛季的前 3 次记录不参与参考**：那时符伤害还没到 1.4% 上限，符的实际效果偏低，拿来估伤害会高估所需符数。按 `round_date`、`id` 排序后排除前 3 轮。

### 1.3 预测目标

不是预测"总符数"一个数，而是逐层输出：

| 输出 | 含义 |
| --- | --- |
| 满员一次伤害 `D1` | 当前属性下 100 人各打一次，对某层 Boss 能造成的伤害 |
| 一次能否打完 | `D1 >= H` 即一次打完 |
| 需补符数 | 一次打不掉时，补多少张符可以打完 |
| 建议次数 | 1 次 / 1.5 次 / 2 次三选一 |
| 预计耗时 | 按建议次数计算 |
| 推荐方案 | 在全局约束下，这一层最终采用的次数和符数 |
| 本周最高层 | 在符、失败次数和总耗时约束下能打到的最深层 |
| 本周总符数 / 总耗时 | 推荐方案汇总 |
| 失败次数 | 输出 `deaths_used` / `deaths_target` / `deaths_gap`；逐层为累计已用次数 |
| 提醒 | 高消耗 Boss、样本不足、失败次数未贴近目标、最后进场时间不足、区间较宽 |

### 1.4 目标函数与约束

**目标函数（字典序）**：

1. 最大化本周最高到达层数；
2. 在最高层相同的前提下，失败次数尽量贴近目标 `target_deaths`（默认 4），即 `|deaths - 4|` 最小；差距相同时优先少于 5 次，不把 5 次用满；
3. 仍相同则最小化总耗时；
4. 再相同则最小化总符数。

失败次数是软目标而不是硬要求：如果 4 次必然导致总耗时（含最后进场预留）超过 60 分钟，则退到 3 次并给出明确警告；如果为了多打一层必须用满 5 次，也会提示没有保留失败余量。

**约束**：

| 约束 | 固定值 | 说明 |
| --- | --- | --- |
| 每人每周符数 | 1 | **硬约束**：每人只有 1 张，不能多张；任何输出不得超过 |
| 本周总符数上限 | `N`（默认 100） | **全周共享硬上限** = 参战人数 × 每人 1 张；默认 100，所有层累计 ≤ `N`，高层和低层争用同一池子 |
| 单层符数上限 | `N`（默认 100） | 单层单次投放最多 `N` 张；同时受"每人 1 张"和全周 `N` 张约束 |
| 每人失败机会 | 5 | 失败次数硬上限；目标用满 4 次、留 1 次余量；1.5 次记 0.5 次失败，2 次记 1 次 |
| 次数取值 | 1 / 1.5 / 2 | 1.5 = 5 个队伍打两次、5 个队伍打一次 |
| 耗时 | 2.5 / 5 / 5 分钟 | 1 次仅高层起点以上为 2.5 分钟；高层起点及以下按普通单层耗时；1.5/2 次都 5 分钟 |
| 高层起点 | 60 | `high_layer_start`；只有**超过**该层才按高层单次耗时，56–60 层仍按普通单层耗时 |
| 最后进场预留 | 2.5 分钟 | 硬约束：累计耗时 + 预留时间 ≤ 60 分钟 |
| 层数顺序 | 60 → 74 | 必须逐层推进，不能跳过；起始层由 `ABYSS_STATS_START_LAYER` 统一配置（默认 60） |
| 单层符伤害 | `T_L` | 来自该轮冻结层配置，通常为 `H_L × 1.4%` |

> 口径已定：默认 100 人 × 每人 1 张 = 全周共享 100 张，不存在"每层独立 100 张"的第二套预算。若高级选项修改参战人数，预算同步改为 `N = 参战人数`。DP 必须在整周累计 `Σ q_L ≤ N` 下逐层分配；同时每层 `q_L ≤ N`，且每人每周最多投放 1 张。由于每层都是全员参战，只要 `Σ q_L ≤ N`，就能把符分配给不同的人，不需要额外的人-层分配约束。

> **2026-12-08 本季覆盖口径**：
> 1. 最高层按 **74** 截断，DP 不再规划 75 层；最高层预测和区间同步截到 74。
> 2. 整周总耗时改为硬约束 **≤60 分钟**。50–55 层固定 6 分钟低层时长；56–60 层每层按普通单层耗时；只有超过 `high_layer_start`（默认 60）的层，1 次才按 2.5 分钟、1.5/2 次按 5 分钟计。
> 3. 约束变为：符 ≤100、失败 ≤5、总耗时 + 最后进场预留 ≤60 分钟；目标为最高层 → 失败次数贴近 4 → 最短耗时 → 最少符。

---

## 2. 现有数据与改造

### 2.1 现有数据可用性

| 表 / 字段 | 用途 | 新口径下的判断 |
| --- | --- | --- |
| `abyss_rounds.element` | 周属性 | 可用，但需要规范化并补等级字段 |
| `abyss_rounds.round_date` / `week_key` | 排序、排除每赛季前 3 次 | 够用 |
| `round_layer_info.layer` | 层号 | 够用 |
| `round_layer_info.boss_name` | 用于 Boss 名单匹配与高消耗提醒 | 够用，不做 Boss 预测 |
| `round_layer_info.times` | 该层实际挑战次数（0/1/1.5/2） | **核心字段**，用于反推一次伤害 |
| `round_layer_info.remaining_hp` | 该层战后剩余血量（万） | 已确认口径；用于精确反推 |
| `talisman_loss.lost_layer` | 每人实际丢符层 | 核心字段，按层计数得到实际符数 |
| `round_layer_configs.boss_hp` | 该轮冻结的 Boss 血量 | **必须使用**，不能只用全局表 |
| `round_layer_configs.talisman_damage` | 该轮冻结的每张符伤害 | **必须使用** |
| `talisman_damage_chart` | 全局默认血量 / 比例 | 仅在轮次无冻结配置时兜底 |
| `abyss_results` | 参战人数、个人伤害 | 用于人数归一和交叉校验 |

### 2.2 关键字段语义与单位

建模前必须先统一以下口径，否则伤害反推会系统性偏差：

- `boss_hp`、`talisman_damage`：内部一律使用**原始数值**；`万 → 原始 × 10000`，`原始 → 万 // 10000`。
- `remaining_hp`：已确认是**战后剩余血量，单位「万」**；反推时 `R_raw = remaining_hp × 10000`。
- `times`：业务口径称 `talisman_loss.times`，当前代码字段落在 `round_layer_info.times`（丢符统计表 2 的"次数"列），两者按同一语义理解；取值为该层实际挑战次数：`0` 未到达，`1` 一轮，`1.5` 半数队伍两轮，`2` 全部两轮。
- `talisman_loss`：每人每轮一条，`lost_layer=0` 表示未丢；某层符数 = `lost_layer = L` 的人数；本周总符数 = `lost_layer > 0` 的人数，硬上限 100。
- `round_layer_configs`：出成绩后会冻结；历史回测必须按轮读取冻结值，不能拿今天的全局比例回算历史。
- **单位收口**：现有 `loss_stats_service._load_hp_map` 用 `// 1_000_000`，得到的是"百万"口径却标成"万"；层配置用 `// 10000` 才是正确的万口径。统一规则：内部只用原始值；展示"万"用 `raw // 10000`；如确需"百万"，单独命名 `raw // 1_000_000`，不再混用。库存的 `boss_hp_wan`、`remaining_hp` 都按"万"处理。

已确认 `remaining_hp` 是战后剩余、单位为万；数据体检仍要抽样核对异常值（大于 `boss_hp`、为负、反推 D1 ≤ 0 等），异常样本跳过而不是强行修正。

### 2.3 新增字段 / 表

> 原则：只加新口径真正需要的东西。Boss 只建"名单表"用于识别，不建完整实体主数据；属性只在轮次上存规范值和等级，不再建属性键值表。

#### P0-1 `season_strength_delta` + `season_strength_delta_log`

按赛季维护属性强度修正，不再把 delta 放在 `seasons` 单列上。

```
season_strength_delta
- id          INT PK AUTO_INCREMENT
- season_id   INT NOT NULL FK -> seasons.id ON DELETE CASCADE
- delta       FLOAT NOT NULL DEFAULT 0   -- 0.10 = 本赛季属性比上赛季强 10%
- note        VARCHAR(255) NULL
- updated_by  VARCHAR(64) NULL
- created_at  DATETIME DEFAULT NOW()
- updated_at  DATETIME DEFAULT NOW() ON UPDATE NOW()
- UNIQUE (season_id)
```

```
season_strength_delta_log
- id          INT PK AUTO_INCREMENT
- season_id   INT NOT NULL
- old_delta   FLOAT NULL
- new_delta   FLOAT NOT NULL
- note        VARCHAR(255) NULL
- changed_by  VARCHAR(64) NULL
- created_at  DATETIME DEFAULT NOW()
- INDEX (season_id, created_at)
```

维护方式：

- 后台提供"赛季强度"维护页，可新增/修改每个赛季的 delta；保存时更新当前表并追加一条 `season_strength_delta_log`，实现历史留痕；
- S17 种子值 `0.10`，其他赛季默认 `0`；
- 预测记录保存实际使用的 `strength_delta` 和 `delta_source`（`season` / `carried_forward` / `default_zero`），便于复盘；
- **缺失退化**：目标赛季没有 delta 记录 → 取上一赛季 delta（`source=carried_forward`，写 warning）；仍然没有 → `0.0`（`source=default_zero`，置信度降一级）。不允许静默把 S17 的 +10% 套到所有赛季。

#### P0-2 `abyss_rounds` 增加规范属性与等级

```
abyss_rounds
+ attribute_canonical VARCHAR(32) NULL  -- 规范化后的属性，如 "风系"
+ attribute_level     VARCHAR(8)  NULL  -- top1 / top2 / other
+ attribute_note      VARCHAR(128) NULL -- 归一说明，如 "3×top2 折算 top1"
+ INDEX (attribute_canonical)
+ INDEX (attribute_level)
```

`element` 保留为原始展示值；`attribute_canonical` / `attribute_level` 用于检索和分组。回填时按 1.2 的规则统一。

#### P0-2A 自定义高消耗 Boss 名单 `high_cost_boss`

```
high_cost_boss
- id              INT PK AUTO_INCREMENT
- canonical_name  VARCHAR(64) NOT NULL
- aliases_json    JSON NULL       -- ["血影", "血影·…"]
- is_active       BOOLEAN NOT NULL DEFAULT TRUE
- note            VARCHAR(255) NULL
- created_at      DATETIME DEFAULT NOW()
- updated_at      DATETIME DEFAULT NOW() ON UPDATE NOW()
- UNIQUE (canonical_name)
```

人工维护，默认种子：血影、绫翼、优子。命中后该层使用保守伤害值 `D1_low` 并提示。

#### P0-2B 赛季 Boss 名单 `season_boss`

```
season_boss
- id              INT PK AUTO_INCREMENT
- season_id       INT NOT NULL FK -> seasons.id ON DELETE CASCADE
- canonical_name  VARCHAR(64) NOT NULL
- aliases_json    JSON NULL
- is_active       BOOLEAN NOT NULL DEFAULT TRUE
- status          VARCHAR(16) NOT NULL DEFAULT 'draft'  -- draft/confirmed/disabled
- alias_of        VARCHAR(64) NULL                      -- 别名指向的规范名
- is_high_cost    BOOLEAN NOT NULL DEFAULT FALSE        -- 高消耗建议
- high_cost_status VARCHAR(16) NOT NULL DEFAULT 'draft' -- 高消耗标记确认状态
- confirmed_by    VARCHAR(64) NULL
- confirmed_at    DATETIME NULL
- note            VARCHAR(255) NULL
- created_at      DATETIME DEFAULT NOW()
- updated_at      DATETIME DEFAULT NOW() ON UPDATE NOW()
- UNIQUE (season_id, canonical_name)
- INDEX (season_id)
- INDEX (status)
```

每个赛季一份，管理端可增改；只有 `status=confirmed` 且 `is_active=true` 的记录参与匹配，`draft` 只做预览提示，`disabled` 不参与。自动提取结果一律为 `draft`，人工确认后生效。

#### P0-2C `round_layer_info` 增加 Boss 匹配结果

```
round_layer_info
+ boss_canonical   VARCHAR(64) NULL      -- 匹配后的规范名
+ boss_match_type  VARCHAR(16) NULL      -- high_cost / season / unknown
+ boss_match_score FLOAT NULL            -- 0~1
+ boss_match_note  VARCHAR(255) NULL     -- 匹配依据/候选/人工备注
+ INDEX (boss_match_type)
```

`boss_name` 保留人工原始输入；匹配结果单独存，便于人工修正和复盘。

#### P0-3 `round_outcome`（每周实际结果快照）

```
round_outcome
- id                    INT PK AUTO_INCREMENT
- round_id              INT NOT NULL FK -> abyss_rounds.id ON DELETE CASCADE
- max_layer_reached     INT NULL
- total_talismans       INT NOT NULL DEFAULT 0
- participant_count     INT NOT NULL DEFAULT 0
- total_attempts        FLOAT NOT NULL DEFAULT 0   -- Σ times
- total_time_minutes    FLOAT NOT NULL DEFAULT 0   -- Σ t(times)，1/1.5/2 次分别为 2.5/5/5
- by_layer_json         JSON NULL
- source                VARCHAR(16) NOT NULL DEFAULT 'auto'
- computed_at           DATETIME DEFAULT NOW()
- UNIQUE (round_id)
```

`by_layer_json` 建议存：

```json
{
  "70": {"times": 1.5, "talismans": 4, "remaining_hp": 0, "d1_est": 72000000, "d1_low": 48000000, "d1_high": 72000000},
  "71": {"times": 2, "talismans": 7, "remaining_hp": 3200, "d1_est": 61000000, "d1_low": 61000000, "d1_high": 61000000}
}
```

用途：固化标签、支持回测、避免每次临时聚合口径漂移。`talisman_loss` 或 `round_layer_info` 变化后由服务重算并 upsert。

#### P0-4 `talisman_forecast`（预测记录）

```
talisman_forecast
- id                    INT PK AUTO_INCREMENT
- round_id              INT NOT NULL FK -> abyss_rounds.id ON DELETE CASCADE
- status                VARCHAR(16) NOT NULL DEFAULT 'draft'  -- draft / published / verified
- rule_version          VARCHAR(32) NOT NULL                  -- 如 rule-v2
- qwen_model            VARCHAR(64) NULL
- attribute_canonical   VARCHAR(32) NULL
- attribute_level       VARCHAR(8) NULL
- strength_delta        FLOAT NOT NULL DEFAULT 0
- delta_source          VARCHAR(24) NOT NULL DEFAULT 'season'  -- season / carried_forward / default_zero
- predicted_top_layer   INT NULL
- top_layer_low         INT NULL
- top_layer_high        INT NULL
- total_talismans       INT NULL
- total_time_minutes    FLOAT NULL
- failures_used         FLOAT NULL
- confidence            VARCHAR(8) NOT NULL                  -- high / medium / low
- confidence_score      FLOAT NOT NULL DEFAULT 0
- n_eff                 FLOAT NOT NULL DEFAULT 0
- matched_rounds        INT NOT NULL DEFAULT 0
- plan_json             JSON NULL    -- 推荐方案 + 三情景范围
- per_layer_json        JSON NULL    -- 每层 D1、三种方案、选择结果
- similar_rounds_json   JSON NULL    -- 参照周及权重
- warnings_json         JSON NULL    -- 高消耗 Boss、未识别 Boss、样本不足、数据异常
- llm_summary           TEXT NULL
- llm_status            VARCHAR(16) NOT NULL DEFAULT 'skipped' -- ok / skipped / failed
- created_at            DATETIME DEFAULT NOW()
- INDEX (round_id, created_at)
```

#### P0-5 `talisman_forecast_feedback`（实战回写）

```
talisman_forecast_feedback
- id                         INT PK AUTO_INCREMENT
- forecast_id                INT NOT NULL FK -> talisman_forecast.id ON DELETE CASCADE
- round_id                   INT NOT NULL
- actual_top_layer           INT NULL
- actual_total_talismans     INT NOT NULL
- actual_total_time_minutes  FLOAT NULL
- actual_failures_used       FLOAT NULL
- actual_by_layer_json       JSON NULL
- residual_top_layer         INT NULL
- residual_total_talismans   INT NULL
- residual_time_minutes      FLOAT NULL
- source                     VARCHAR(16) NOT NULL DEFAULT 'auto'
- note                       VARCHAR(255) NULL
- filled_by                  VARCHAR(64) NULL
- created_at                 DATETIME DEFAULT NOW()
- UNIQUE (forecast_id)
- INDEX (round_id)
```

#### P1 `forecast_calibration`（偏差修正）

```
forecast_calibration
- id               INT PK AUTO_INCREMENT
- scope_type       VARCHAR(24) NOT NULL   -- layer / layer_band / attribute_level / global
- scope_key        VARCHAR(128) NOT NULL
- bias_d1_ratio    FLOAT NOT NULL DEFAULT 0
- bias_talismans   FLOAT NOT NULL DEFAULT 0
- sample_count     INT NOT NULL DEFAULT 0
- alpha            FLOAT NOT NULL DEFAULT 0.3
- updated_at       DATETIME DEFAULT NOW()
- UNIQUE (scope_type, scope_key)
```

> 周后自动总结与反思新增的表（`weekly_reflection`、`reflection_attribution`、`reflection_suggestion`、`reflection_action_log`、`reflection_memory`）见 15.8；`forecast_calibration` 增加 `bias_cap`。

### 2.4 参照样本过滤

一条历史"周 × 层"记录要进入参照，必须满足：

1. 轮次早于目标轮次，不能使用未来数据；
2. 不是该赛季前 3 次记录；
3. `times > 0`（该层实际打过）；
4. `boss_hp > 0`、`talisman_damage > 0`；
5. `remaining_hp` 能换算且不出现明显异常（如大于 `boss_hp`、为负）。

不满足的记录跳过，不强行补 0。

---

## 3. 逐层伤害估计

### 3.1 记号

| 符号 | 含义 |
| --- | --- |
| `H_L` | 目标轮次第 `L` 层 Boss 原始血量 |
| `T_L` | 目标轮次第 `L` 层每张符伤害（原始值） |
| `D1_L` | 当前属性下 100 人各打一次对第 `L` 层的伤害 |
| `r_L` | `D1_L / H_L`，一次伤害占 Boss 血量的比例 |
| `N` | 参战人数，默认 100 |
| `q` | 该层使用的符数 |
| `a` | 该层挑战次数，取值 1 / 1.5 / 2 |
| `t(a)` | 该层耗时，默认 `2.5 × a` 分钟 |
| `f(a)` | 该层额外失败次数，`a - 1` |

### 3.2 从历史反推 D1

对每个历史"周 × 层"样本，读取冻结的 `H`、`T`、实际 `times=a`、该层符数 `q`、剩余血量 `R_wan`，先换算 `R = R_wan × 10000`。

#### 情况 A：剩余血量 `R > 0`（没有打完）

假设剩余血量是全部尝试和丢符结束后的剩余，且没有溢出伤害：

```
D1 = max(0, (H - R - q × T) / a)
```

这是最可靠的反推：分子是实际打掉的血量，除以尝试次数就是一次满员伤害。若结果 ≤ 0，说明数据口径有误，跳过该样本并记录数据异常。

#### 情况 B：剩余血量 `R = 0`（打完了）

打完只能得到下界，因为可能有溢出伤害。令 `B = max(0, H - q × T)`：

| 实际次数 `a` | `D1_low` | `D1_high` | 说明 |
| --- | --- | --- | --- |
| 1 | `B` | `H` | 一次 + q 符打完，`D1 ≥ B`；上界按无溢出取 `H` |
| 1.5 | `B / 1.5` | `B` | 一次 + q 符没打完，1.5 次打完 |
| 2 | `B / 2` | `B / 1.5` | 1.5 次 + q 符没打完，2 次打完 |

点估计取区间中点；保守规划用 `D1_low`，乐观区间用 `D1_high`。

> 如果 `remaining_hp` 的语义不是"战后剩余"，情况 B 的区间法仍然可用；只是情况 A 不能直接用。因此第一步数据体检要拿 3~5 个历史轮次人工核对。

#### 人数归一

历史参战人数不一定是 100，按线性归一：

```
D1_per100 = D1 × (100 / N_history)
```

`N_history` 取该轮 `abyss_results` 行数；缺失时按 100。

#### 属性强度修正

只对其他赛季的参照样本应用：

```
D1_adjusted = D1_per100 × (1 + strength_delta)
```

当前赛季样本不再乘，因为当前赛季数据已经体现当前强度。`strength_delta` 取目标赛季 `season_strength_delta.delta`；缺失时按 P0-1 的规则退化（上一赛季 delta → `0.0`），并在预测记录里写 `delta_source`。S17 种子值为 `0.10`，后台可增改并写 `season_strength_delta_log` 留痕。

### 3.3 分层聚合与退化

对每层 `L`，先把候选样本限制在与目标等级一致的集合内，再按 1.2 的优先级装入：

```
候选桶 = [当前赛季同属性, 当前赛季同等级, 其他赛季同属性, 其他赛季同等级, 全局]
逐桶加入样本，计算该层 n_eff；达到阈值就停止
```

等级窗口（仅 `multi_tier` 生效）：

- 默认样本池 = 目标等级 rank ± `level_window_default` 档（默认 1）：`window=0` 严格同档，`window=1` 上下各一档，`window=2` 上下各两档；
- 窗口内样本**等权**参与加权中位数/分位数，只有时间衰减和匹配权重，没有按档距再乘系数；
- 窗口内可用样本仍少于 `min_samples_per_tier`（默认 8）时，按 rank 继续逐档放宽，直到达标或覆盖全部档位；
- 每层记录 `level_window`（实际宽度）、`level_window_default`、`level_window_extended`、`level_relax_steps`、`level_used` 和样本数，并写入警告；
- `legacy` 只有 top1/top2/other，窗口恒为 0（严格同档），不做放宽。

样本权重：

```
w = exp(-Δweeks / 12) × match_weight
match_weight: 同属性 1.0，同等级 0.8，全局 0.6
```

有效样本量：

```
n_eff = (Σw)² / Σw²
```

聚合：

```
D1_mid_L  = 加权中位数(D1_mid 样本)
D1_low_L  = 加权中位数(D1_low 样本)
D1_high_L = 加权中位数(D1_high 样本)
```

小样本收缩：

```
D1 = (n_eff × D1_sample + k × D1_prior) / (n_eff + k)   k = 5
```

`D1_prior` 按以下顺序取：

1. 同层、全属性的加权中位数；
2. 相邻层（±1、±2）同属性/同等级的 `r = D1/H`，乘目标层 `H`；
3. 全局同层中位数；
4. 全局所有层 `r` 的中位数 × 目标 `H`；
5. 仍没有则 `r = 0.5`，置信度 `low`，并写"无历史同层样本，按保守假设"。

跨层借用时加难度衰减：

```
D1_target = r_neighbor × H_target × decay^(ΔL)   decay = 0.98
```

含义：越往高层，单次伤害占 Boss 血量的比例通常会下降，借用低层数据时要保守。

### 3.4 置信度

每层独立计算：

```
score = 0.40 × min(1, n_eff / 8)
      + 0.25 × max(0, 1 - CV / 0.4)
      + 0.20 × 数据完整度（剩余血量/次数/Boss 名是否齐全）
      + 0.15 × (1 - 是否跨层外推)
```

| 等级 | 条件 |
| --- | --- |
| `high` | `n_eff ≥ 8`、`CV ≤ 0.25`、无跨层外推、无高消耗 Boss 提醒 |
| `medium` | `n_eff ≥ 4`、`CV ≤ 0.4` |
| `low` | 其他；`n_eff < 2` 或纯先验估计时强制 `low` |

本周置信度取预测最高层之前各层的最低档，避免"底层很准、顶层很飘"却整体显示高置信度。

---

## 4. 逐层决策模型

### 4.1 单层三种方案

对第 `L` 层，给定 `H`、`T`、`D1`：

```
方案 A：a = 1
  damage = D1
  q1 = 0                      if damage >= H
     = ceil((H - damage)/T)   otherwise
  time = 2.5 分钟      # 仅当 L > high_layer_start；否则按普通单层耗时
  failure = 0

方案 B：a = 1.5
  damage = 1.5 × D1
  q15 = 0                     if damage >= H
      = ceil((H - damage)/T)  otherwise
  time = 5 分钟          # 与 2 次相同，1.5 不省时间
  failure = 0.5

方案 C：a = 2
  damage = 2 × D1
  q2 = 0                      if damage >= H
     = ceil((H - damage)/T)   otherwise
  time = 5 分钟
  failure = 1
```

约束：

- `q ≤ N`，且全周累计 `Σq_L ≤ N`；每人每周最多投放 1 张；
- `T > 0`，否则无法用符补伤害；
- 如果 `D1` 已经 ≥ `H`，方案 A 直接打完，B/C 只增加耗时，默认不推荐；
- 如果三种方案都不可行，该层不可达，本周最高层到此为止。

**时间规则**：超过 `high_layer_start`（默认 60）的层，1 次 2.5 分钟；`high_layer_start` 及以下（如 56–60 层）按普通单层耗时（默认 1 分钟）。1.5 次和 2 次在所有层都按 5 分钟。1.5 次相对 2 次省 0.5 次失败，相对高层 1 次省符但多花 2.5 分钟；它**不省时间**。因此 1.5 和 2 在时间维度等价，取舍看符数和失败次数。

**去重**：如果 B 的符数、失败次数、耗时都不优于 A，则 B 被支配；C 同理。只把非支配方案送进全局规划。

### 4.2 "补符"与"多打"的收益比较

对每层输出以下对比，回答"哪个更划算"：

| 对比 | 符数变化 | 额外耗时 | 失败变化 | 每失败对应符数 | 每分钟对应符数 |
| --- | --- | --- | --- | --- | --- |
| B vs A | 省 `q1 - q15` | `2.5` 分钟 | 多 `0.5` | `(q1-q15)/0.5` | `(q1-q15)/2.5` |
| C vs A | 省 `q1 - q2` | `2.5` 分钟 | 多 `1` | `(q1-q2)/1` | `(q1-q2)/2.5` |
| B vs C | B 多耗 `q15 - q2` | `0` 分钟 | B 少 `0.5` | `(q15-q2)/0.5` | — |

解释：

- 如果 `q1=0`，一次就打完了，直接用 A。
- B/C 都比 A 多 2.5 分钟；B 和 C 之间**时间相同**，1.5 次不省时间。
- 如果 B 的 `q15 ≤ q2`，B 同时省符、省失败，直接支配 C。
- 如果 `q15 > q2`，B 用额外符换 0.5 次失败；是否值得由全局 DP 结合符预算和失败预算决定。
- 如果 B/C 能省符，**是否采用不取决于单层，而取决于省下来的符能不能让本周多打一层**。这正是下面动态规划要解决的问题。
- 单层表里给出"每失败对应符数"和"每分钟对应符数"，方便用户理解取舍；最终推荐以全局计划为准。

### 4.3 全局资源分配（动态规划）

**问题**：从 60 层逐层往上，每层选择一种方案（1/1.5/2 次 + 补符），在**全周累计符数 ≤ `N`（默认 100）**、失败次数 ≤ 5、**累计耗时 + 最后进场预留 ≤ 60 分钟**的约束下，按下列字典序求最优：

1. 最大化最高层；
2. 失败次数贴近 `target_deaths`（默认 4）：`|deaths - 4|` 最小，差距相同时优先少于 5 次；
3. 总耗时最小；
4. 总符数最少。

`N` 张符是全周共享池，低层多用一张，高层就少一张。`reserve_last_attempt_time` 默认 2.5 分钟（沿用 1 次耗时），保证第 5 次仍有时间进场；默认 `reserve_mode=cap`，DP 的可用时间上限为 `60 - reserve`。`reserve_mode=validate_only` 时 DP 仍可用满 60 分钟，只在结果中校验预留是否足够，不足则告警。

**状态**：

```
dp[l][t][f] = 打完前 l 层、已用 t 张符、已用 f 个 0.5 单位失败次数时的最小总耗时
t ∈ [0, N]         # N = 参战人数 × 每人 1 张，默认 100
f ∈ [0, 10]        # 5 次 = 10 个 0.5 单位
```

**转移**：

```
for 每层 L:
  for 每个状态 (t, f):
    for 方案 (a, q, time, fail):
      if t + q <= N and f + 2*fail <= 10
         and dp[L][...] + time + reserve <= 60:
        dp[L+1][t+q][f+2*fail] = min(dp[L+1][...], dp[L][...] + time)
```

**终止**：

- 记录每个层数 `L` 可达状态中按目标字典序最优的一个；
- 选最大 `L`；同层内依次比较 `|deaths - 4|`、是否用满 5 次、总耗时、总符数；
- 回溯得到每层采用的方案，即"推荐方案"；
- 每层与汇总输出 `deaths_used`、`deaths_target`、`deaths_gap`（逐层为累计值）。

复杂度约 `20 × (N+1) × 11 × 3`，`N=100` 时约 6.7 万次状态转移，单次预测毫秒级，不需要外部求解器。

**为什么不是逐层贪心**：

- 低层多补几张符可能让高层少打一次，反之亦然；
- 失败次数和符数是两种不同资源，单层"局部最优"会饿死高层；
- 动态规划能明确回答"这 5 次失败机会花在哪几层最值、怎样贴近 4 次目标"。

**时间口径（已定，不再可切换）**：

- 超过 `high_layer_start`（默认 60）的层，1 次 2.5 分钟；该起点及以下按普通单层耗时；
- 1.5 次 5 分钟；
- 2 次 5 分钟；
- 1.5 与 2 在时间维度等价，1.5 省 0.5 次失败（相对 2）；若 1.5 与 2 符数相同，优先 1.5；若 1.5 需要更多符，因时间相同且失败次数更少，默认仍优先 1.5，除非符数差距导致无法维持当前最高层；最终由 DP 的"层数 → 失败贴近目标 → 时间 → 符数"顺序决定。

### 4.4 Boss 名单与匹配（不预测 Boss）

不推断本周会出现哪个 Boss，但每周人工录入的 Boss 名要能识别，才能决定伤害取值和提醒。维护两级名单：

1. **高消耗 Boss 名单**：由历史丢符数据统计候选，人工确认后生效；`season_boss.is_high_cost=true` 且 `high_cost_status=confirmed` 才按高消耗处理；
2. **赛季 Boss 名单** `season_boss`：每个赛季一份，记录该赛季出现过的 Boss；新 Boss 由人工确认后加入。

**高消耗候选口径**：

- 只统计已到达层（`times>0`），排除当轮最高层；
- 基线为同层其它 Boss 的丢符均值；
- 丢符数 ≥10，且（高于基线 50% 或绝对高出 ≥10）算候选；
- 候选写回 `is_high_cost=true`，但 `high_cost_status` 保持 `draft`，只提示不参与匹配。

**每周录入流程**：

1. 管理在丢符统计页录入本周每层 `boss_name`（沿用现有 `round_layer_info.boss_name`）；
2. `boss_matcher` 做名称规范化：去空格、全半角、去装饰符，小写化拉丁字符；
3. 依次匹配：
   - 精确命中规范名/别名：`score=1.0`；
   - 包含/被包含：`score=0.85`；
   - 编辑距离相似度 `1 - dist/max(len)`，≥ `0.75` 视为候选（错字、简称容错）；
4. 优先级：**confirmed 高消耗 > confirmed 赛季 > 未识别**；命中高消耗即按高消耗处理；
5. `draft` 记录不参与匹配，只写入“草稿候选：xxx（待确认）”提示；
6. 写入 `round_layer_info.boss_canonical` / `boss_match_type` / `boss_match_score` / `boss_match_note`。

**处理规则**：

| 匹配结果 | 伤害取值 | 提示 |
| --- | --- | --- |
| 命中 confirmed 高消耗 | 该层用 `D1_low`（保守） | "该层 Boss 属于高消耗名单，实际伤害可能低于模型" |
| 命中 `season_boss` | 正常取历史 `D1_mid` | 无 |
| 都不命中 | 用同层先验/相邻层外推，置信度 `low` | "未识别 Boss，已按层先验估算；请确认是否加入赛季 Boss 名单" |

补充：

- 高消耗层决策开关 `high_cost_mode`：
  - `prefer_talisman`（默认）：优先 1 次 + 补符，只有该层补符不可行或剩余周符预算不够时才回退到 1.5/2 次；
  - `prefer_attempts`（可选回退）：允许改打 1.5/2 次省符；
  - 两种模式都仍然用 `D1_low` 估算高消耗层伤害。
- 匹配阈值 `0.75` 可配置；低于阈值不强行匹配，避免把新 Boss 误认成老 Boss；
- 同一层有多个候选时取最高分；分数相同优先 confirmed 高消耗，其次更长名称；
- 未识别但存在 draft 记录时，只提示“草稿候选”，不改变匹配结果；
- 人工确认后重新匹配该轮，confirmed 记录才参与；
- 高消耗 Boss 的影响已经部分体现在历史 `D1` 分布里；这里改取 `D1_low` 是为了防止中位数低估尾部风险，不是另起一套算法。

### 4.5 不确定性与三情景

`D1` 本身有区间。用三个情景分别跑一次动态规划：

| 情景 | 使用的 D1 | 用途 |
| --- | --- | --- |
| 保守 | `D1_low` | 给出最低可达层、最多符数、最长时间 |
| 期望 | `D1_mid` | 作为主推荐 |
| 乐观 | `D1_high` | 给出最高可达层、最少符数、最短时间 |

输出：

- 主方案用期望情景；
- `top_layer_low/high`、总符数范围、总耗时范围来自保守/乐观情景；
- 如果三个情景的最高层不一致，置信度降一级；
- 如果保守和乐观差距特别大（例如差 3 层以上），强制显示"区间较宽，仅供参考"。

### 4.6 算例（假设数据，仅说明计算过程）

假设目标层 `L=70`：

- `H = 97,550,000`（层 70 血量）
- `T = 1,365,700`（约 1.4%）
- 参照样本估计 `D1 = 72,000,000`（一次打掉约 73.8%）

三种方案：

| 方案 | 尝试伤害 | 缺口 | 需补符 | 耗时 | 额外失败 |
| --- | --- | --- | --- | --- | --- |
| A 1 次 | 72,000,000 | 25,550,000 | `ceil(25,550,000/1,365,700)=19` | 2.5 min | 0 |
| B 1.5 次 | 108,000,000 | 0 | 0 | 5 min | 0.5 |
| C 2 次 | 144,000,000 | 0 | 0 | 5 min | 1 |

单层对比：

- B 比 A 少用 19 张符，多 2.5 分钟、0.5 次失败；
- 每失败省符 = 38 张；
- 每分钟省符 = 7.6 张；
- B 与 C 都是 5 分钟；本例 B、C 都不需要补符，B 少 0.5 次失败，所以 B 支配 C。

如果本周符数紧张、后面还有 71~74 层要打，B 可能更划算；如果符数充足且只想最快，A 更划算。最终由全局 DP 在"先层数、再失败次数贴近 4、再时间、最后符数"的目标下决定。

---

## 5. 参照数据与权重（Boss 只做名单匹配，不做相似度）

### 5.1 只做属性 + 时间的样本筛选

新口径下不再计算 Boss 相似度，也不做总符数回归。参照数据的"相似"由以下规则决定：

1. 属性优先级（1.2 的五级桶）；
2. 层号必须一致（同层比较）；同层无样本才跨层借用；
3. 时间衰减：`exp(-Δweeks/12)`；
4. 参战人数归一：`D1 × 100 / N_history`；
5. 属性强度修正：其他赛季样本乘 `(1 + strength_delta)`，delta 取目标赛季的 `season_strength_delta`，缺失按 P0-1 退化；
6. Boss 名单匹配只决定该层用正常伤害、保守伤害还是先验兜底，不参与样本相似度计算。

数值型特征（层号、血量、符伤害、人数、次数）都在伤害反推和方案计算中直接使用，不做 z-score 相似度。这样避免把"层号相近但 Boss 不同"误当成相似。

### 5.2 样本不足时的退化顺序

| 级别 | 条件 | 处理 |
| --- | --- | --- |
| L0 | 当前赛季同属性、同层，`n_eff ≥ 4` | 直接使用 |
| L1 | 当前赛季同等级、同层 | 加入样本，权重 0.8 |
| L2 | 其他赛季同属性、同层 | 应用强度修正 |
| L3 | 其他赛季同等级、同层 | 应用强度修正，权重 0.8 |
| L4 | 相邻层同属性/同等级 | 用 `D1/H` 比例借层，乘 `0.98^ΔL` |
| L5 | 全局同层 | 仅作先验 |
| L6 | 完全无数据 | `r=0.5`，`low`，标"仅供参考" |

每层独立退化，不要求整周所有层都处在同一级别。

在进入上述退化前，先确定等级窗口：`multi_tier` 默认纳入目标档 ±`level_window_default` 档（默认 1），窗口内样本等权；若仍不足 `min_samples_per_tier`，再按 rank 逐档扩大。实际窗口宽度与额外放宽档数记入结果；这只是扩大候选范围，具体每层仍按 L0→L6 顺序补桶。

---

## 6. Qwen 的角色与编排

### 6.1 职责边界

| 步骤 | 执行者 | 是否交给模型 |
| --- | --- | --- |
| 属性规范化、等级判定 | 后端规则 | 否 |
| Boss 名单匹配（别名/简称/错字） | 后端规则 | 否 |
| 参照样本筛选 | SQL / 服务层 | 否 |
| D1 反推、人数归一、强度修正 | Python | 否 |
| 单层三方案、补符数、耗时 | Python | 否 |
| 全局动态规划 | Python | 否 |
| 置信度、护栏 | Python | 否 |
| 解释为什么这样分配、提醒风险 | Qwen | **是** |
| 写库、反馈修正 | 服务层 | 否 |

**模型选型**：`qwen-plus`。解释任务不需要 `qwen-max`，`qwen-plus` 在质量、速度和成本之间更平衡；网关已验证 `qwen-plus` 存在且可调用。

### 6.2 流程图

```mermaid
flowchart TD
    A[输入：属性 + 本周 Boss 名] --> A2[Boss 名单匹配<br/>自定义高消耗 / 赛季 / 未识别]
    A2 --> B[规范化属性/判定等级<br/>读取赛季 delta]
    B --> C[检索参照样本<br/>五级优先级 + 排除每赛季前3次]
    C --> D[逐层反推 D1<br/>人数归一 + 强度修正 + 收缩]
    D --> E[单层三方案<br/>1/1.5/2 次 + 补符 + 耗时]
    E --> F[全局动态规划<br/>最高层→贴近4次→耗时→符数]
    F --> G{护栏检查<br/>预算/边界/一致性/样本量}
    G -- 不通过 --> H[降级：宽区间/保守方案/仅供参考]
    G -- 通过 --> I[组装 LLM 输入<br/>仅聚合数值，无 uid/昵称]
    I --> J{Qwen 可用?}
    J -- 是 --> K[Qwen 生成解释与风险提示]
    J -- 否/超时/格式错 --> L[模板解释]
    K --> M[输出数字校验<br/>不得含未授权数值]
    L --> M
    H --> M
    M --> N[返回前端 + 落库 talisman_forecast]
    N --> O[实战后回写 round_outcome / feedback]
    O --> P[偏差修正<br/>EWMA 调整 D1 比例]
    P --> D
```

### 6.3 调用契约

**System Prompt（要点）**：

```
你是深渊成绩系统的数据解释助手。
你只能使用用户提供的 JSON 中的数字，不得自行计算、推算或编造任何数值。
不得修改、建议修改或质疑给定数值；你的任务是解释逐层方案、资源取舍和风险。
重点解释：为什么某层选 1 次/1.5 次/2 次；补符和多打一次各自省/费多少；1.5 与 2 同为 5 分钟、1.5 只省失败；哪些层受高消耗 Boss 影响；哪些 Boss 未识别；样本是否足够。
如果信息不足，直接说"样本不足，仅供参考"。
不得输出 uid、昵称或任何个人身份信息。
输出必须是 JSON：
{"summary":"...","layer_notes":["..."],"tradeoff_note":"...","risks":["..."],"confidence_note":"..."}
```

**User JSON（示例）**：

```json
{
  "week_key": "S17-W08",
  "attribute": "风系",
  "attribute_level": "top2",
  "strength_delta": 0.10,
  "participant_count": 100,
  "budget": {"talismans": 100, "failures_per_person": 5, "time_minutes": {"1": 2.5, "1.5": 5, "2": 5}},
  "prediction": {
    "top_layer": {"point": 73, "low": 71, "high": 74},
    "total_talismans": 38,
    "total_time_minutes": 62.5,
    "failures_used": 3.5,
    "confidence": "medium",
    "n_eff": 5.8,
    "matched_rounds": 4
  },
  "layers": [
    {
      "layer": 70,
      "boss_hp": 97550000,
      "talisman_damage": 1365700,
      "boss_canonical": "冰霜巨龙",
      "boss_match_type": "season",
      "d1": 72000000,
      "can_clear_once": false,
      "options": [
        {"attempts": 1, "talismans": 19, "time_minutes": 2.5, "failure_cost": 0},
        {"attempts": 1.5, "talismans": 0, "time_minutes": 5.0, "failure_cost": 0.5},
        {"attempts": 2, "talismans": 0, "time_minutes": 5.0, "failure_cost": 1}
      ],
      "recommended": {"attempts": 1.5, "talismans": 0, "time_minutes": 5.0, "failure_cost": 0.5},
      "comparison": {"b_vs_a_save_talismans": 19, "b_vs_a_extra_minutes": 2.5, "b_vs_a_talismans_per_failure": 38},
      "high_cost_boss_warning": []
    }
  ],
  "warnings": ["同层样本仅 3 个", "S17 强度按 +10% 修正"]
}
```

**输出校验**：

- 必须是合法 JSON，字段只允许白名单；
- 文本中出现的数字必须来自输入 JSON 的数值集合（允许单位后缀）；
- 如果模型说"建议把 1.5 次改成 2 次"之类超出解释范围的建议，丢弃该段，用模板；
- 失败不影响主结果。

### 6.4 降级

| 情况 | 处理 |
| --- | --- |
| 未配置 Key / 开关关闭 | 不调用，模板解释，`llm_status=skipped` |
| 超时、429、5xx | 重试 1 次，仍失败用模板 |
| 非 JSON / 字段不符 | 丢弃，模板，`llm_status=failed` |
| 文本含未授权数字 | 丢弃模型文本，用模板 |
| 模型建议修改方案 | 忽略，保留 DP 结果 |

---

## 7. 输出结构

### 7.1 响应 JSON

```json
{
  "round_id": 58,
  "week_key": "S17-W08",
  "attribute": "风系",
  "attribute_level": "top2",
  "strength_delta": 0.10,
  "delta_source": "season",
  "prediction": {
    "top_layer": {"point": 73, "low": 71, "high": 74},
    "total_talismans": 38,
    "total_time_minutes": 62.5,
    "failures_used": 3.5,
    "confidence": "medium",
    "confidence_score": 0.61,
    "n_eff": 5.8,
    "matched_rounds": 4
  },
  "plan": [
    {
      "layer": 70,
      "boss_hp": 97550000,
      "talisman_damage": 1365700,
      "boss_canonical": "冰霜巨龙",
      "boss_match_type": "season",
      "d1": 72000000,
      "d1_ratio": 0.738,
      "can_clear_once": false,
      "options": [
        {"attempts": 1, "talismans": 19, "time_minutes": 2.5, "failure_cost": 0, "feasible": true},
        {"attempts": 1.5, "talismans": 0, "time_minutes": 5.0, "failure_cost": 0.5, "feasible": true},
        {"attempts": 2, "talismans": 0, "time_minutes": 5.0, "failure_cost": 1, "feasible": true}
      ],
      "recommended": {"attempts": 1.5, "talismans": 0, "time_minutes": 5.0, "failure_cost": 0.5},
      "comparison": {
        "b_vs_a_save_talismans": 19,
        "b_vs_a_extra_minutes": 2.5,
        "b_vs_a_talismans_per_failure": 38,
        "b_vs_a_talismans_per_minute": 7.6
      },
      "high_cost_boss_warning": [],
      "confidence": "medium",
      "n_eff": 3.2,
      "fallback_level": "L1"
    }
  ],
  "warnings": [
    "同层样本仅 3 个，已向同等级属性借样本",
    "S17 属性强度按 +10% 修正"
  ],
  "llm_summary": "...",
  "llm_status": "ok",
  "rule_version": "rule-v2"
}
```

### 7.2 页面展示

- **顶部结论**：本周建议打到 `71~74` 层，预计 `38` 张符、`62.5` 分钟，置信度中等。
- **逐层表**：层数、Boss 血量、每张符伤害、一次伤害、一次能否打完、`q1/q15/q2`、三种耗时（1.5 与 2 都是 5 分钟）、推荐方案。
- **推荐方案高亮**：来自全局 DP，不要按单层局部最优高亮。
- **取舍列**：B/C 相对 A 省多少符、多多少分钟；B 相对 C 省多少失败。
- **Boss 匹配提示**：高消耗命中显示橙色标签；未识别显示黄色标签并提示补充赛季名单。
- **样本信息**：匹配周数、`n_eff`、退化级别；低置信度时整块浅黄底 + "仅供参考"。
- **高级选项**：参战人数、符预算、失败预算、赛季 delta（可临时覆盖）、Boss 名单入口；默认收起。

### 7.3 输出原则

- 主结果是"逐层方案 + 本周计划"，不是一个孤立的符数。
- 必须同时给出区间/情景、样本量、置信度；只给一个数字视为不合格。
- 区间来源是 `D1_low` / `D1_mid` / `D1_high` 三次 DP，不是拍脑袋加减百分比。
- 低置信度、高消耗 Boss 命中或未识别 Boss 时，推荐按保守情景备符，并显式提示。

---

## 8. 兜底与误判拦截

| 失败模式 | 检测 | 处理 |
| --- | --- | --- |
| 历史样本太少 | 排除前 3 次后有效轮次 < 3，或 `n_eff < 2` | 用全局/相邻层先验；`low`；宽区间 + "仅供参考" |
| 属性从没出现 | 五级桶都无同属性，只能同等级/全局 | 用同等级；仍无则全局；`low` |
| 某层从没打到 | 同层无 `times>0` 样本 | 用相邻层 `D1/H` 外推，乘 `0.98^ΔL`；标"外推" |
| `remaining_hp` 语义不对 | 反推 D1 ≤ 0 或 > H 的样本比例高 | 跳过异常样本，改用情况 B 区间法；提示数据体检 |
| 单位混用 | H、T、R 数量级明显不对 | 拒绝该样本；启动时校验；展示层单独换算 |
| DP 无解 | 所有方案都超预算 | 输出实际最高可达层，不编造更高层 |
| 模型文本含未授权数字 | 数字不在输入集合 | 丢弃模型文本，用模板 |
| 模型建议改方案 | 文本出现"建议改成…次" | 忽略，保留 DP 结果 |
| 高消耗 Boss | 录入 Boss 命中 `high_cost_boss` | 该层用 `D1_low`；橙色提醒 |
| Boss 未识别 | 两级名单都未命中，或最高相似度 < 0.75 | 用同层先验/相邻层外推；`low`；提示"未识别 Boss，请补充赛季名单" |
| 符数越界 | `q_L > N` 或 `Σq_L > N` | 直接拒绝该方案；不输出超预算结果 |
| 三情景最高层差距过大 | `high - low ≥ 3` | 置信度降级；强制"区间较宽，仅供参考" |
| 结果与上周同属性差异过大 | 最高层差 ≥ 3 或总符数差 > 50% | 标记"需人工复核"，不自动发布 |

硬边界：

```
每人每周符数 ≤ 1
0 ≤ q_L ≤ N
Σ q_L ≤ N                   # 全周共享硬上限，N = 参战人数（默认 100）
0 ≤ 失败次数 ≤ 5
ABYSS_LAYER_MIN ≤ top_layer ≤ ABYSS_LAYER_MAX
方案必须满足 a × D1 + q × T ≥ H
```

任何输出只要出现 `Σq_L > N`、`q_L > N` 或"每人超过 1 张"，直接判为非法结果，拒绝返回并记录异常。

---

## 9. 反馈闭环

### 9.1 触发与回写

实战结束后，以下任一动作触发：

1. 保存 `round_layer_info`（Boss、次数、剩余血量）；
2. 提交/修改 `talisman_loss`；
3. 手动点击"确认本周结果"。

统一重算 `round_outcome`：

```
max_layer_reached = max(layer where times > 0)
total_talismans   = count(talisman_loss where lost_layer > 0)
total_attempts    = Σ times_L
total_time        = Σ_{times_L > 0} t(times_L)   # t(1)=2.5, t(1.5)=5, t(2)=5
by_layer_json     = 每层 times / talismans / remaining_hp / d1_est
```

然后 upsert `talisman_forecast_feedback`：

```
residual_top_layer       = actual_top_layer - predicted_top_layer
residual_total_talismans = actual_total_talismans - predicted_total_talismans
residual_time_minutes    = actual_total_time_minutes - predicted_total_time_minutes
```

幂等：`UNIQUE(forecast_id)`，重复提交只更新。

### 9.2 修正规则

修正的对象是 **D1 比例**，不是直接改总符数；这样修正后重新跑 DP，逐层方案仍然自洽。

```
actual_d1_ratio = actual_D1 / H
predicted_d1_ratio = predicted_D1 / H
e = actual_d1_ratio - predicted_d1_ratio
bias_t = α × e + (1 - α) × bias_{t-1}      α = 0.3
r_adjusted = r_est × (1 + clamp(bias_t, -0.2, +0.2))
```

作用范围优先级：

| 范围 | 键 | 最小样本 |
| --- | --- | --- |
| `layer` | 具体层号 | 3 |
| `layer_band` | 如 70-74 | 5 |
| `attribute_level` | 旧方案 top1/top2/other；分值制 SS+/SS/S/A/B/C/D | 8 |
| `global` | 全局 | 10 |

规则：

- 细范围样本不足自动退到粗范围；
- 修正幅度限制在 ±20%；
- 只保留每个范围最近 10 条反馈，旧样本按时间衰减；
- 异常残差（`|e| > 3σ`）不进入 EWMA，标记人工复核；
- 修正只作用于 D1，不直接改推荐方案；每次重新跑单层方案和 DP；
- 置信度不因修正而提高，避免"越修越自信"。

### 9.3 防污染

- 手动修改实际值必须填写 `note` / `filled_by`；
- 反馈值必须来自 `talisman_loss` / `round_layer_info` 自动计算，或人工确认；
- 每周最多修正一次同一 `forecast_id`；
- 如果连续 3 周同方向偏差，先检查数据口径（尤其是 `remaining_hp` 和 `times`），再调模型。

> 周次关闭后的自动总结与反思见第 15 节。

---

## 10. 评测

### 10.1 回测数据

- **范围**：所有已完成、且同时具备 `round_layer_info` + `talisman_loss` + 冻结层配置的轮次；
- **排除**：每个赛季前 3 次记录（与线上参照口径一致）；
- **首批**：S17 已完成且不在前 3 次的轮次；不足则用 S16 排除前 3 次后的 10~20 轮；
- **冷启动子集**：属性首次出现、某层首次有数据的轮次，单独统计；
- **防泄漏**：预测第 `t` 轮时只能用 `round_date < t` 的轮次；不得使用第 `t` 轮的 `times`、`talisman_loss`、`remaining_hp`、`boss_name`。目标轮次的 `H`、`T` 使用当时已知/继承的层配置；如果该轮配置是事后编辑的，回测改用上一轮生效配置。
- **Boss 名时点**：如果历史 `boss_name` 是战后补录，只用于事后高消耗分析，不进入预测；如果录入时点早于战斗，才可用于本周高消耗提醒。回测报告要注明采用哪种口径。

### 10.2 指标

| 目标 | 指标 | 定义 | MVP 目标 |
| --- | --- | --- | --- |
| 最高层 | 精确命中率 | `pred == actual` | 记录 |
| 最高层 | ±1 层命中率 | `|pred - actual| ≤ 1` | ≥ 80% |
| 最高层 | MAE | 层数绝对误差 | ≤ 1.0 |
| 总符数 | MAE | `mean(|pred - actual|)` | 记录 |
| 总符数 | WAPE | `Σ|pred-actual| / Σactual` | ≤ 25%~30% |
| 总符数 | 区间覆盖率 | 实际值落在 `[low, high]` 的比例 | ≥ 75% |
| 总耗时 | MAE | 实际耗时 = `Σ_{times_L>0} t(times_L)`，`t(1)=2.5`、`t(1.5)=5`、`t(2)=5`；与预测耗时比较 | ≤ 5 分钟/周 |
| 次数决策 | 准确率 | 实际 `times` 与推荐 `a` 一致（允许 ±0.5） | ≥ 70% |
| 次数决策 | 混淆矩阵 | 1 / 1.5 / 2 三类的预测 vs 实际 | 记录 |
| 方案可行性 | 回放通过率 | 用实际 D1 回放推荐方案，能否打通预测最高层 | ≥ 80% |
| 资源使用 | 符数/失败误差 | 实际用量 - 预测用量 | 记录 |
| 置信度 | 分层校准 | 高/中/低档的实际误差和覆盖率 | 高档应明显优于低档 |

### 10.3 基线

必须对比：

1. **全 1 次 + 补符**：每层都打一次，不够就补符；
2. **全 1.5 次 + 补符**：每层都打 1.5 次，不够再补符；
3. **全 2 次 + 补符**：每层都打两次，不够再补符；
4. **上周同层**：直接沿用上周同层的次数和符数；
5. **同属性等级中位数**：同属性等级历史同层的中位数；
6. **纯 LLM 直接报数**：作为反例，验证"模型不参与数值"的必要性。

### 10.4 回测流程

```
for t in 已完成轮次（按日期升序）:
    if t 是所在赛季前 3 次: 跳过
    train = 早于 t 的轮次，按五级优先级取样本
    delta = season_strength_delta(t.season)  # 缺失按 P0-1 退化
    pred = forecast(train, t.attribute, delta)
    actual = round_outcome[t]
    记录 pred/actual/confidence/n_eff/fallback_level/高消耗命中/未识别 Boss
汇总总体、分赛季、分属性等级、分置信度、冷启动
```

输出：

- `forecast_backtest_detail.csv`：逐轮逐层明细；
- 控制台摘要：总体指标 + 基线对比 + 分档指标；
- 误差分布和次数混淆矩阵（可选图片）。

实现为只读脚本 `backend/backtest_forecast.py`，不写预测表。

### 10.4.1 三套样本池配置对比（2026-12，4 折 walk-forward）

可复现命令：`cd backend && python forecast_cli.py backtest --compare-levels`。三套配置使用同一批 fold、同一份样本池重打标签。

| 指标 | A 严格同档（window=0） | B 上下各一档（window=1） | C 旧方案（legacy + 折算） |
| --- | --- | --- | --- |
| 最高层精确命中率 | 50.00% | 50.00% | 50.00% |
| 最高层 ±1 命中率 | 75.00% | 75.00% | 75.00% |
| 最高层 MAE | 2.00 层 | 2.00 层 | 2.00 层 |
| 总符 WAPE | 4.92% | 4.92% | 4.15% |
| 总符 MAE | 4.75 张 | 4.75 张 | 4.00 张 |
| 次数判断准确率 | 77.19% | 77.19% | 77.19% |
| 平均每层样本量 | 0.553 | 0.553 | 0.421 |
| 额外放宽层数（fold） | 76（4/4） | 38（2/4） | 0 |

分值制每档样本量（全库周×层）：SS+ 18、SS 0、S 26、A 17、B 14、C 34。B 的 ±1 窗口覆盖了 A 需要放宽才能拿到的样本，因此 A/B 精度完全一致；B 相对 A 减少了一半的额外放宽层，但相对 C 的 WAPE 仍差 0.77pp，且 SS 无样本。历史属性组件数量：1 个 34 条、2 个 40 条、3 个 35 条，超过 3 个 0 条。

结论：B 未明显优于 A 和 C，默认继续保持旧方案（`legacy`）；`multi_tier + level_window_default=1` 保留为可配置选项，待 SS 档样本积累到 ≥5 条后再复测。

### 10.5 MVP 验收门槛

- 最高层 ±1 命中率 ≥ 80%；
- 总符数 WAPE ≤ 25%~30%；
- 区间覆盖率 ≥ 75%；
- 次数决策准确率 ≥ 70%；
- 推荐方案回放通过率 ≥ 80%；
- 在 `high/medium` 子集上明显优于"全 1 次 + 补符"和"上周同层"基线；
- `low` 档必须覆盖大部分冷启动和样本不足场景，不能"自信且大错"。

---

## 11. Qwen 接入配置

### 11.1 接入性质

本项目使用的是**第三方 OpenAI 兼容网关**，不是阿里云官方 DashScope 域名：

```
QWEN_BASE_URL=https://maas.qianwenaiapi.com/compatible-mode/v1
```

因此：

- 不要硬编码官方 DashScope 地址；
- 所有 OpenAI 兼容客户端（`openai` SDK、httpx）都可以用；
- 默认模型 `qwen-plus`；
- 如果网关后续更换域名或模型名，只改环境变量，不改代码。

### 11.2 本地配置

项目根目录 `.env`：

```
QWEN_BASE_URL=https://maas.qianwenaiapi.com/compatible-mode/v1
QWEN_API_KEY=<本地实际 Key，不写入文档>
QWEN_MODEL=qwen-plus
QWEN_TIMEOUT=20
FORECAST_LLM_ENABLED=true
```

`.gitignore` 已加入：

```
.env
.env.*
!.env.example
```

本地检查结果：

- `.env` 已创建，Key 长度 116，前缀打码为 `sk-ws-***`，末尾 `KAGY`；
- 本机 Process / User / Machine 环境中原本没有 `QWEN_API_KEY`、`QWEN_BASE_URL`、`DASHSCOPE_API_KEY`、`OPENAI_API_KEY`、`OPENAI_BASE_URL`；
- 当前目录不是 git 仓库，但 `.gitignore` 规则已就位，后续 `git init` 会生效；
- 文档、代码、前端都不出现明文 Key。

### 11.3 连通性验证结果

使用 `.env` 中的配置实测：

| 请求 | 结果 |
| --- | --- |
| `GET /models` | HTTP 200，返回 195 个模型，包含 `qwen-plus` |
| `POST /chat/completions`，`model=qwen-plus` | HTTP 200，返回 `model=qwen-plus`，回复 `Pong!` |

结论：Key、地址、模型名均可用。验证脚本只从 `.env` 读取 Key，输出中对 Key 做了替换，不打印明文。

### 11.4 服务器配置

上云服务器时：

1. 在项目目录创建 `.env`，权限设为仅服务用户可读（Linux `chmod 600 .env`）；
2. systemd 使用 `EnvironmentFile`：

```ini
[Service]
EnvironmentFile=/opt/abyss_score/.env
```

3. 或用容器 secret / 云平台环境变量注入；
4. 不要把 Key 写进 Dockerfile、镜像层、Git、Nginx 配置或前端构建变量；
5. 日志中不打印 Authorization 头；异常信息如果可能包含 Key，先做替换；
6. Key 泄露时立即在网关侧吊销并轮换，不通过改代码"补救"。

### 11.5 代码侧约定

```python
from openai import OpenAI
import os

client = OpenAI(
    api_key=os.getenv("QWEN_API_KEY"),
    base_url=os.getenv("QWEN_BASE_URL"),
)
```

- 只在后端调用；
- 超时 20 秒，失败重试 1 次；
- `temperature=0.2`、`max_tokens=800`；
- 发送内容只包含聚合数值，不含 uid、昵称、原始战报；
- 模型失败时用模板解释，主结果不受影响。

---

## 12. 工程落点

### 12.1 后端文件

```
backend/app/models/
  round_outcome.py                  # 新增
  talisman_forecast.py              # 新增
  talisman_forecast_feedback.py     # 新增
  forecast_calibration.py           # 新增 P1，增加 bias_cap
  season_strength_delta.py          # 新增：每赛季一条当前 delta
  season_strength_delta_log.py      # 新增：delta 变更留痕
  high_cost_boss.py                 # 新增：自定义高消耗 Boss 名单
  season_boss.py                    # 新增：赛季 Boss 名单
  weekly_reflection.py              # 新增：每周反思主记录
  reflection_attribution.py         # 新增：归因明细
  reflection_suggestion.py          # 新增：建议与确认状态
  reflection_action_log.py          # 新增：建议/自动调整操作日志
  reflection_memory.py              # 新增：供后续检索的反思记忆
  abyss_round.py                    # 改：+ attribute_canonical / attribute_level
  round_layer_info.py               # 改：+ boss_canonical / boss_match_type / boss_match_score / boss_match_note

backend/app/services/
  attribute_service.py              # 属性规范化、等级判定
  boss_matcher.py                   # Boss 名称规范化、别名/简称/错字匹配
  boss_catalog_service.py           # 两级 Boss 名单维护、重新匹配
  season_delta_service.py           # 赛季 delta 增改 + 留痕
  forecast_damage.py                # D1 反推、人数归一、强度修正、收缩
  forecast_planner.py               # 单层三方案 + 全局 DP
  forecast_service.py               # 编排、落库、反馈
  qwen_explainer.py                 # Qwen 调用、模板降级、输出校验
  round_outcome_service.py          # round_outcome 重算（或并入 forecast_service）
  reflection_service.py             # 触发、对比、建议、确认、落库
  reflection_attributor.py          # 归因规则与证据字段
  reflection_report.py              # 周报模板 + Qwen 措辞
  reflection_memory_service.py      # 反思记忆写入与检索

backend/app/schemas/
  forecast.py                       # Pydantic 请求/响应
  reflection.py                     # 反思请求/响应

backend/app/api/routers/admin.py    # 增加 /admin/forecast/*
backend/app/api/routers/reflection.py  # 增加 /admin/reflection/*
backend/app/main.py                 # include reflection router
backend/alembic/versions/xxxx_add_talisman_forecast.py
backend/alembic/versions/xxxx_add_weekly_reflection.py
backend/backtest_forecast.py        # 只读回测
backend/audit_forecast_data.py      # 数据体检：单位、remaining_hp、前3次、属性/Boss 覆盖
backend/requirements.txt            # + openai>=1.0
```

### 12.2 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/admin/forecast/options` | 属性列表、当前轮、默认参数、当前赛季 delta、Boss 名单 |
| `POST` | `/api/admin/forecast/predict` | `{round_id?, attribute, ...高级覆盖}` → 逐层方案 + 本周计划 |
| `GET` | `/api/admin/forecast/{round_id}` | 读取该轮最新预测 |
| `POST` | `/api/admin/forecast/feedback` | 回写实际值或触发 `round_outcome` 重算 |
| `GET` | `/api/admin/forecast/backtest` | 触发/读取回测摘要（只读） |
| `GET/POST/PUT` | `/api/admin/forecast/season-deltas` | 赛季 delta 列表、新增、修改（自动写 log） |
| `GET` | `/api/admin/forecast/season-deltas/log` | 查看 delta 变更历史 |
| `GET/POST/PUT` | `/api/admin/forecast/boss-lists` | 自定义高消耗名单 + 赛季 Boss 名单维护 |
| `POST` | `/api/admin/forecast/boss-match` | 对指定轮次重新匹配已录入的 Boss 名 |
| `POST` | `/api/admin/reflection/run` | `{round_id, force?}` 手动触发/重跑周后反思 |
| `GET` | `/api/admin/reflection/list` | 按周列出反思记录 |
| `GET` | `/api/admin/reflection/{round_id}` | 某轮最新反思详情（对比/归因/周报/建议） |
| `POST` | `/api/admin/reflection/suggestions/{id}/approve` | 通过建议并写入对应配置 |
| `POST` | `/api/admin/reflection/suggestions/{id}/reject` | 驳回建议 |
| `GET` | `/api/admin/reflection/memory` | 按属性/层段查反思记忆提示 |

### 12.3 前端

- `frontend/src/views/admin/TalismanForecast.vue`；
- `frontend/src/views/admin/WeeklyReflection.vue`（列表 + 详情）；
- 路由 `/admin/forecast`、`/admin/reflections`；
- `AdminLayout.vue` 增加"符数推断"和"周后反思"菜单项；
- 默认只显示属性选择 + 结论卡片 + 逐层表；
- 高级选项折叠；低置信度和高消耗 Boss 提醒置顶；
- 管理员可见，队长不展示。

### 12.4 配置项

```
QWEN_BASE_URL=https://maas.qianwenaiapi.com/compatible-mode/v1
QWEN_API_KEY=...
QWEN_MODEL=qwen-plus
QWEN_TIMEOUT=20
FORECAST_LLM_ENABLED=true
FORECAST_MIN_ROUNDS=3
FORECAST_MIN_SAMPLES=4
FORECAST_SHRINK_K=5
FORECAST_TOTAL_TALISMANS=100
FORECAST_FAILURES_PER_PERSON=5
FORECAST_MINUTES_1=2.5
FORECAST_MINUTES_15=5
FORECAST_MINUTES_2=5
FORECAST_BOSS_MATCH_THRESHOLD=0.75
REFLECTION_MIN_STREAK=2
REFLECTION_AUTO_STREAK=3
REFLECTION_DELTA_STEP_CAP=0.05
REFLECTION_DELTA_TOTAL_CAP=0.15
REFLECTION_EWMA_ALPHA_MIN=0.1
REFLECTION_EWMA_ALPHA_MAX=0.4
REFLECTION_EWMA_CAP_MIN=0.1
REFLECTION_EWMA_CAP_MAX=0.2
REFLECTION_BACKTEST_WINDOW=5
REFLECTION_SUGGESTION_TTL_DAYS=14
```

---

## 13. 最小可用版本实现顺序

| 阶段 | 内容 | 交付物 | 验收 |
| --- | --- | --- | --- |
| 0. 数据体检与单位收口 | 确认 `times` 为实际挑战次数、`remaining_hp` 为战后剩余（万）；统一 H/T/R 为原始值，修正 `//1_000_000` 与 `//10000` 混用；统计每赛季前 3 次、属性/Boss 覆盖；建属性规范化映射 | 体检报告 + 异常清单 + 单位修复清单 | 能明确回答"哪些轮次可用、D1 反推是否合理、哪些展示值需要改" |
| 1. 赛季 delta 表 | 建 `season_strength_delta` + `season_strength_delta_log`；S17 种子 0.10；实现增改、留痕、缺失退化（上一赛季 → 0） | delta 模型/服务/接口 | 任意赛季可查、可改、可追溯；缺失时 `delta_source` 正确 |
| 2. Boss 两级名单 | 建 `high_cost_boss`、`season_boss`；实现名称规范化、别名/简称/错字匹配、每周录入匹配、未识别提示；`round_layer_info` 存匹配结果 | Boss 匹配服务 + 名单维护接口 | 自定义命中→保守伤害；赛季命中→正常；未识别→先验+提示 |
| 3. D1 反推脚本 | `forecast_damage.py`：D1 反推、人数归一、delta 修正、五级取样、收缩 | 对任意历史轮次输出逐层 D1 | 人工抽 3~5 轮，D1 与 `remaining_hp`/`times` 对得上 |
| 4. 单层方案 + 全局 DP + 回测 | `forecast_planner.py`：1/1.5/2 次三方案、补符、耗时（1.5=5 分钟）、全周 `N`（默认 100）张共享预算、失败 5 次；`backtest_forecast.py` 回测 | 逐层方案 + 本周计划 + 回测指标 | 约束不越界；DP 可手工复算；达到 10.5 的 MVP 门槛 |
| 5. 持久化与接口 | 新增 P0 表与迁移；`round_outcome` 重算；`/admin/forecast/*` 预测、反馈、delta、Boss 名单接口 | 可保存、查询、回写 | 重复预测/回写幂等；预算和每人 1 张硬约束生效 |
| 6. 管理端页面 | `TalismanForecast.vue` + 路由 + 菜单；新增赛季 delta、Boss 名单维护区 | 页面完成"选属性 → 看方案 → 反馈"及名单维护 | 低置信度、高消耗、未识别 Boss 提醒正确展示 |
| 7. 接入 Qwen | `qwen_explainer.py`；环境变量；模板降级；数字校验 | 页面出现解释文本 | 超时/坏 JSON 自动降级；无明文 Key |
| 8. 反馈修正 | `forecast_calibration` + EWMA；异常残差拦截 | 后续预测带修正 | 修正幅度 ≤ ±20%；长期偏差可观测 |
| 9. 反思对比与归因 | 建 `weekly_reflection`、`reflection_attribution`；周次关闭/数据完整后触发；规则对比 + 证据归因；不接 Qwen | 反思记录 + 归因 JSON | 每轮能生成对比、主因/次因、未解释残差；证据字段完整可核对 |
| 10. 周报与页面 | `reflection_report.py`（模板 + Qwen）；`WeeklyReflection.vue` 列表/详情 | 可读周报 + 页面 | Qwen 失败自动模板；周报数字可追溯；历史可按周回看 |
| 11. 建议确认与防抖 | `reflection_suggestion`、`reflection_action_log`、`reflection_memory`；通过/驳回；EWMA 限幅自动微调；防抖规则 | 建议审批 + 操作日志 + 反思记忆 | 默认不自动生效；仅 EWMA 限幅自动；连续偏差不被过度修正 |

**建议先做 0~4**：属性、delta、Boss 名单可以先用手工常量/小表跑通，但"伤害反推 + 逐层方案 + 全周 DP + 回测"必须先过门槛。如果纯规则打不过"全 1 次 + 补符"基线，接 Qwen 只会让错误更可信。Qwen 配置已经验证，可在第 7 步直接接入。第 9~11 步（周后反思）在 8 之后做，先保证预测和反馈本身可信，再让反思去调参。

---

## 14. 已达成的口径结论

1. **全周符数共享 `N` 张（默认 100）**：100 人 × 每人 1 张，全周累计 ≤ `N`；单层 ≤ `N`；每人每周只能 1 张，不能多张。DP 在 `Σq_L ≤ N` 下逐层分配，任何输出超过即判为非法；高级选项改人数时 `N` 同步变化。
2. **`times` / `remaining_hp` 口径**：`times` 是该层实际挑战次数（1/1.5/2，0 表示未到达）；`remaining_hp` 是战后剩余血量、单位「万」。内部 H/T/R 全部用原始值；`万 → raw × 10000`，`raw → 万 // 10000`；修正现有 `// 1_000_000` 的"百万"口径误标成"万"的问题。
3. **1.5 次耗时 = 5 分钟**：与 2 次相同；1.5 次相对 2 次只省 0.5 次失败，不省时间；相对 1 次省符但多 2.5 分钟。时间维度上 1.5 和 2 等价。
4. **赛季 delta 表**：每赛季一条可增改记录，S17 = +10%；保存时写 `season_strength_delta_log` 留痕；预测记录保存 `strength_delta` 与 `delta_source`；缺失时按"上一赛季 delta → 0.0"退化。
5. **Boss 两级名单**：`high_cost_boss`（自定义高消耗） + `season_boss`（每赛季）；每周录入 Boss 名后做别名/简称/错字匹配；自定义命中 → `D1_low` + 提示；赛季命中 → 正常；都不命中 → 先验 + `low` + "未识别 Boss"。
6. **Qwen 只做解释**：不参与 D1、单层方案、DP、区间和落库；第三方 OpenAI 兼容网关配置已验证，Key 走 `.env`，不进仓库/文档/前端。
7. **不再保留旧算法**：不预测 Boss、不回归总符数；统一为"逐层伤害反推 + 1/1.5/2 方案 + 全周资源 DP"。

## 15. 周后自动总结与反思

> 定位：预测是"事前下注"，反思是"事后复盘"。本节只做对比、归因、建议和留档，不改变第 4 节的预测算法；所有数值仍由规则计算，Qwen 只负责把结论写成周报。

### 15.1 触发点

| 触发方式 | 条件 | 说明 |
| --- | --- | --- |
| 自动触发 | 本周实际数据录完，或周次关闭 | `round_outcome` 重算完成、且数据完整度检查通过后触发 |
| 自动补跑 | 定时任务发现"已关闭但无反思"的轮次 | 例如每周固定时间扫描，防止遗漏 |
| 管理员手动重跑 | 管理员在页面点击"重新反思" | 生成新版本，不覆盖旧版本 |

**数据完整度检查**（不通过则 `status=insufficient_data`，只提示缺什么，不做归因）：

- `round_outcome` 存在，`max_layer_reached > 0`；
- 到达层都有 `times`、`talisman_loss` 记录；
- `participant_count > 0`；
- `H`、`T` 可读且单位正常；
- Boss 名允许缺失，但缺失时会在归因里标记"Boss 数据缺失"。

**幂等与版本**：

- 同一 `forecast_id`  + 同一 `actual_snapshot_hash` 的自动触发只生成一次；
- 实际数据修改或管理员重跑，`reflection_version + 1`，旧版本保留；
- 没有对应预测时，`status=no_forecast`，不强行编造对比。

### 15.2 对比口径

统一从 `talisman_forecast` 取预测，从 `round_outcome` + `round_layer_info` 取实际。

| 对比项 | 预测值 | 实际值 | 偏差定义 |
| --- | --- | --- | --- |
| 最高层 | `predicted_top_layer` | `round_outcome.max_layer_reached` | `actual - predicted`；正数=实际更高 |
| 总符数 | `total_talismans` | `round_outcome.total_talismans` | `actual - predicted`；正数=低估 |
| 逐层符数 | `per_layer_json[L].recommended.talismans` | `by_layer_json[L].talismans` | `actual - predicted`；逐层 MAE/WAPE |
| 每层次数 | `per_layer_json[L].recommended.attempts` | `by_layer_json[L].times` | 精确命中 / ±0.5 命中 |
| 耗时 | `total_time_minutes` | `Σ_{times>0} t(times)`，`t(1)=2.5`、`t(1.5)=5`、`t(2)=5` | `actual - predicted` 分钟 |
| 失败次数 | `failures_used` | `Σ max(0, times_L - 1)` | `actual - predicted` |
| 预算 | 方案内 `Σq ≤ N` | 实际 `round_outcome.total_talismans` | 是否越界、是否剩很多符未用 |
| Boss 识别 | 预测时写入的 `boss_match_type` | 实际 Boss 名与两级名单匹配结果 | 高消耗漏配 / 未识别 / 正常 |

补充指标：

```
top_layer_hit      = (actual_top == predicted_top)
top_layer_near     = (|actual_top - predicted_top| <= 1)
total_q_error      = actual_total - predicted_total
total_q_error_pct  = total_q_error / max(predicted_total, 1)
layer_q_mae        = mean(|actual_q[L] - predicted_q[L]|)
layer_q_wape       = Σ|actual_q[L] - predicted_q[L]| / max(Σ actual_q[L], 1)
attempt_accuracy   = mean(actual_times[L] == predicted_attempts[L])
attempt_near       = mean(|actual_times[L] - predicted_attempts[L]| <= 0.5)
d1_bias            = mean((actual_d1[L] - predicted_d1[L]) / max(actual_d1[L], 1))
```

`actual_d1[L]` 用第 3.2 节同一套反推公式，从实际 `H/T/times/q/remaining_hp` 重新计算；这是判断 delta、样本和 Boss 归因的关键证据。

### 15.3 归因：不只报差多少，要判原因

归因由规则引擎完成，每个原因必须带**可核对证据字段**。Qwen 不参与判定。

| 归因类型 | 触发信号 | 证据字段（写入 `reflection_attribution.evidence_json`） | 建议动作 |
| --- | --- | --- | --- |
| `delta_error` | `|d1_bias| ≥ 8%`，且同方向层数 ≥ 60% | `d1_pred`、`d1_actual`、`d1_bias`、`layers_consistent`、`valid_layers`、`delta_used`、`delta_source`、`implied_delta` | 建议调整赛季 delta（待确认） |
| `boss_high_cost_miss` | 实际 Boss 在高消耗名单，但预测时 `match_type != high_cost`；或高消耗层符数残差 ≥ 20% | `layer`、`boss_raw`、`boss_canonical`、`match_type`、`match_score`、`high_cost_expected`、`q_pred`、`q_actual`、`q_residual_pct` | 加入/修正高消耗名单（待确认） |
| `boss_unrecognized` | 实际 `match_type = unknown`，至少 1 层 | `layer`、`boss_raw`、`match_score`、`candidate_list`、`q_pred`、`q_actual` | 加入赛季 Boss 名单（待确认） |
| `sample_bias` | 参照样本最高层 < 实际最高层 - 5；或 `n_eff < 4`；或外推层数 > 0；或样本最大周距 > 8 周 | `sample_layer_min/max/mean`、`actual_top_layer`、`n_eff`、`fallback_level`、`extrapolated_layers`、`max_week_distance`、`matched_rounds` | 补数据/人工复核，不自动调参 |
| `attempt_decision_error` | 实际 `times` 与推荐 `attempts` 不一致，且发生在高层或 ≥30% 到达层 | `layer`、`a_pred`、`a_actual`、`q_pred`、`q_actual`、`time_pred`、`time_actual`、`failure_pred`、`failure_actual`、`mismatch_direction` | 复核 DP 目标/阈值（待确认） |
| `allocation_order_error` | 总符数误差 ≤ 10%，但逐层 MAE > 3；或低层多投、高层少投 | `total_q_error_pct`、`layer_q_mae`、`low_layer_overuse`、`high_layer_shortfall`、`predicted_top_layer`、`actual_top_layer`、`top_residual_layers` | 复核 DP 顺序/平局规则（待确认） |
| `data_quality` | 数据缺失、单位异常、反推 D1 ≤ 0 或 > H | `missing_fields`、`anomaly_samples`、`unit_warnings` | 修数据；不调参 |
| `random_or_unmodeled` | 以上规则均未过阈值 | `unexplained_ratio`、`residual_std`、`n_eff` | 不调整，继续观察 |

**打分与主因**：

```
impact_share = 该原因可解释的绝对残差 / 总绝对残差
score        = min(1, 证据强度 × (0.5 + 0.5 × impact_share) × 置信系数)
```

- `score ≥ 0.5` 且 `impact_share ≥ 0.3` 才能成为 `primary_cause`；
- 其余过阈值的进入 `secondary_causes`；
- 都不过阈值 → `random_or_unmodeled`，不允许硬凑原因；
- `unexplained_residual` 必须落表，提醒"模型没解释的部分还有多少"；
- 证据字段必须原样保存，前端可展开核对，不能只写一句"样本偏差"。

**典型判定顺序**：

1. 先看数据质量，数据不可信就不归因；
2. 再看 Boss 匹配（未识别/高消耗漏配），因为它是单层大偏差的常见原因；
3. 再看 D1 偏差是否与 delta 同向且跨层一致；
4. 再看样本覆盖（是否只参照了低层/早期）；
5. 再看次数决策和符投放顺序；
6. 最后才是 `random_or_unmodeled`。

### 15.4 反思产物：周报总结

每次反思生成一份人可读的周报，落 `weekly_reflection.report_text` / `report_json` 留档。

周报固定包含：

1. **一句话结论**：预测 vs 实际的最高层、总符数、耗时；
2. **逐层差异 Top N**：偏差最大的 3~5 层，列出预测/实际符数、次数、耗时；
3. **归因**：主因 + 次因，每条带一句证据；
4. **建议**：待确认的建议列表，标注"自动/需确认"；
5. **置信度与样本**：本次反思的证据是否充分；
6. **防抖说明**：如果因为连续偏差不足/幅度不够而没有调整，要明确写"本次不调整"。

Qwen 输入只包含规则算好的结构化结果：

```json
{
  "week_key": "S17-W08",
  "attribute": "风系",
  "delta": {"used": 0.10, "source": "season"},
  "prediction": {"top_layer": 73, "total_talismans": 38, "time_minutes": 62.5, "failures": 3.5},
  "actual": {"top_layer": 72, "total_talismans": 44, "time_minutes": 65.0, "failures": 4.0},
  "comparison": {"top_layer_error": -1, "total_q_error": 6, "total_q_error_pct": 0.158, "layer_q_mae": 2.1, "attempt_accuracy": 0.7},
  "attribution": [
    {"cause": "attempt_decision_error", "confidence": "medium", "evidence": {"layer": 70, "a_pred": 1, "a_actual": 1.5}},
    {"cause": "sample_bias", "confidence": "low", "evidence": {"sample_layer_max": 71, "actual_top_layer": 72}}
  ],
  "suggestions": [
    {"type": "review_planner", "status": "pending"},
    {"type": "update_season_delta", "status": "pending", "current": 0.10, "suggested": 0.12}
  ]
}
```

Qwen 输出只允许：

```json
{
  "headline": "...",
  "summary": "...",
  "layer_notes": ["..."],
  "cause_narrative": "...",
  "suggestion_narrative": "...",
  "confidence_note": "..."
}
```

校验：

- 文本中的数字必须来自输入 JSON；
- 不得新增/修改建议或数值；
- 不得输出 uid、昵称；
- 失败/超时/格式错 → 用固定模板生成周报，`llm_status=failed`。

### 15.5 建议与确认：默认不自动生效

#### 建议类型

| 建议类型 | 目标 | 默认状态 | 是否可自动 |
| --- | --- | --- | --- |
| `add_high_cost_boss` | 自定义高消耗名单 | `pending` | 否 |
| `fix_boss_match` | 某层 Boss 匹配 | `pending` | 否 |
| `add_season_boss` | 赛季 Boss 名单 | `pending` | 否 |
| `update_season_delta` | 赛季 delta 表 | `pending` | 否 |
| `adjust_ewma_alpha` | EWMA `alpha` | `pending` | **是**，限幅 |
| `adjust_ewma_bias_cap` | EWMA `bias_cap` | `pending` | **是**，限幅 |
| `review_planner` | DP 目标/阈值 | `pending` | 否 |
| `add_reference_data` | 参照样本 | `pending` | 否 |
| `manual_review` | 人工复核 | `pending` | 否 |

- 默认全部 `pending`，管理员在反思详情页逐条"通过/驳回"；
- 通过后才调用对应服务写入（加 Boss、改 delta、改 EWMA 参数），并写 `reflection_action_log`；
- 同一条建议只允许一个未决实例（`reflection_id + suggestion_type + target_key` 唯一），避免刷屏；
- 未处理建议 2 周后 `expired`。

## 16. 已实现的解释器扩展点（规则实现，未接模型）

- 代码位置：`backend/app/services/talisman_forecast/interpreter.py`
- 协议：`ForecastInterpreter.interpret(context)`，返回 `{status, provider, summary}`
- 当前实现：`RuleInterpreter`，只生成结构化规则摘要，不调用任何外部服务
- 选择入口：`get_interpreter(settings)`；配置项 `forecast_settings.llm_enabled` 默认关闭
- 将来接入 Qwen：实现同一协议并在 `get_interpreter` 中按配置返回；数值推断与解释保持解耦
- 推断记录同时写入 `llm_status`（`disabled` / `skipped`）与 `llm_summary`


#### 唯一自动生效：EWMA 微调

只允许调整已有的 EWMA 参数，且必须同时满足：

1. 连续 ≥ 3 周同方向归因（不是单周）；
2. 反思置信度 `high`；
3. 该原因 `impact_share ≥ 0.5`；
4. 最近 5 轮回测 WAPE 不因调整而变差（变差 > 2 个百分点则转人工）；
5. 调整幅度受限：

| 参数 | 当前 | 允许范围 | 单次步长 | 冷却 |
| --- | --- | --- | --- | --- |
| `alpha` | 0.3 | 0.1 ~ 0.4 | ≤ 0.05 | 2 周 |
| `bias_cap` | 0.2 | 0.1 ~ 0.2 | ≤ 0.05 | 2 周 |

6. 只调整方向明确的情况：连续同向残差 → 可增大 `alpha`；残差反复变号（过度修正）→ 减小 `alpha` 或 `bias_cap`；
7. 每次自动调整都写 `reflection_action_log`（`action=auto_applied`），记录 `before_json` / `after_json`。

除以上参数外，**任何 delta、Boss 名单、DP 目标、权重、阈值都不得自动生效**。

### 15.6 反思积累参与后续检索

把每次反思压缩成"教训"写入 `reflection_memory`，供后续预测检索：

| 字段 | 说明 |
| --- | --- |
| `scope_type` | `attribute_level` / `layer_band` / `boss` / `layer` |
| `scope_key` | 如 `top2|70-74`、`boss:血影` |
| `lesson_type` | `underestimate_talismans` / `overestimate_talismans` / `delta_low` / `delta_high` / `attempt_under` / `attempt_over` / `boss_unknown` |
| `direction` | `under` / `over` |
| `avg_residual` | 平均残差（正=低估） |
| `sample_count` | 参与该教训的周数 |
| `confidence` | high / medium / low |
| `last_round_id` | 最近一次来源轮次 |
| `expires_at` | 过期时间（默认 8 周） |

使用方式：

- 新一周预测前，按 `attribute_level` + `layer_band` 检索最近 8 周记忆；
- 在输出 `warnings_json` / `reflection_hint` 中提示，例如："同类 top2 属性近 2 周连续低估 3~5 张，建议按区间上限备符"；
- **不直接改数值**；如果管理员已批准 delta/Boss 调整，新参数已经进入模型，不需要重复修正；
- 如果同一教训连续出现 3 周，升级为 `manual_review` 或参数调整建议。

### 15.7 防自我强化与防抖

| 规则 | 具体要求 |
| --- | --- |
| 连续周数 | 参数调整建议至少 2 周同方向；EWMA 自动调整至少 3 周 |
| 幅度阈值 | 总符数误差 ≥ 10% 或 ≥ 3 张；D1 偏差 ≥ 8%；逐层 MAE ≥ 2 张 |
| 阻尼 | 建议修正量 = 估计偏差 × 0.5，再夹到单次上限 |
| 单次上限 | delta 单次 ≤ 0.05；EWMA `alpha`/`bias_cap` 单次 ≤ 0.05 |
| 累计上限 | 赛季 delta 相对种子值累计不超过 ±0.15 |
| 冷却 | 同一参数 2 周内不重复自动调整 |
| 反向保护 | 2 周内刚做过反方向调整，必须人工确认 |
| 回测闸门 | delta/DP 建议先在最近 5~10 轮回测；WAPE 变差 > 2 个百分点则拒绝或转人工 |
| 低置信度 | 反思 `low`、数据不完整、主因是 `random_or_unmodeled`/`data_quality` 时，不得自动调整 |
| 解释比例 | 主因 `impact_share < 0.5` 时，只记录不建议调参 |
| 反转监测 | 调整后下一周残差变号且幅度变大 → 回滚或暂停自动调整，转人工 |
| 记录可追溯 | 所有建议、通过/驳回、自动调整、回滚都写 `reflection_action_log` |

核心原则：**只因为"证据连续、方向一致、幅度够、回测不变差"才调整；单周大偏差只记录，不调参。**

### 15.8 数据结构

#### `weekly_reflection`（反思主记录）

```
weekly_reflection
- id                    INT PK AUTO_INCREMENT
- round_id              INT NOT NULL FK -> abyss_rounds.id
- forecast_id           INT NULL FK -> talisman_forecast.id
- reflection_version    INT NOT NULL DEFAULT 1
- status                VARCHAR(24) NOT NULL   -- completed / insufficient_data / no_forecast / failed
- trigger_type          VARCHAR(16) NOT NULL   -- auto / manual / scheduled
- triggered_by          VARCHAR(64) NULL
- actual_snapshot_hash  VARCHAR(64) NULL       -- 幂等用
- actual_snapshot_json  JSON NULL
- comparison_json       JSON NULL              -- 15.2 的全部指标
- attribution_json      JSON NULL              -- 主因/次因/未解释残差汇总
- primary_cause         VARCHAR(32) NULL
- secondary_causes_json JSON NULL
- report_json           JSON NULL              -- Qwen/模板周报结构化结果
- report_text           TEXT NULL              -- 人可读周报
- llm_model             VARCHAR(64) NULL
- llm_status            VARCHAR(16) NOT NULL DEFAULT 'skipped'
- created_at            DATETIME DEFAULT NOW()
- updated_at            DATETIME DEFAULT NOW() ON UPDATE NOW()
- UNIQUE (forecast_id, reflection_version)
- INDEX (round_id, created_at)
```

#### `reflection_attribution`（归因明细）

```
reflection_attribution
- id                 INT PK AUTO_INCREMENT
- reflection_id      INT NOT NULL FK -> weekly_reflection.id ON DELETE CASCADE
- cause_type         VARCHAR(32) NOT NULL   -- delta_error / boss_high_cost_miss / ...
- scope_type         VARCHAR(24) NULL       -- layer / layer_band / attribute_level / boss / global
- scope_key          VARCHAR(128) NULL
- direction          VARCHAR(16) NULL       -- under / over
- confidence         VARCHAR(8) NOT NULL    -- high / medium / low
- score              FLOAT NOT NULL DEFAULT 0
- explained_residual FLOAT NOT NULL DEFAULT 0
- evidence_json      JSON NOT NULL          -- 15.3 的可核对字段
- rule_id            VARCHAR(32) NULL
- created_at         DATETIME DEFAULT NOW()
- INDEX (reflection_id)
- INDEX (cause_type)
```

#### `reflection_suggestion`（建议与确认状态）

```
reflection_suggestion
- id                   INT PK AUTO_INCREMENT
- reflection_id        INT NOT NULL FK -> weekly_reflection.id ON DELETE CASCADE
- suggestion_type      VARCHAR(32) NOT NULL
- target_key           VARCHAR(128) NOT NULL  -- boss:血影 / season:S17 / ewma:alpha
- current_value_json   JSON NULL
- suggested_value_json JSON NULL
- reason               VARCHAR(255) NULL
- evidence_json        JSON NULL
- auto_applicable      BOOLEAN NOT NULL DEFAULT FALSE
- status               VARCHAR(16) NOT NULL DEFAULT 'pending'
                       -- pending / approved / rejected / auto_applied / expired
- applied_at           DATETIME NULL
- applied_by           VARCHAR(64) NULL
- expires_at           DATETIME NULL
- created_at           DATETIME DEFAULT NOW()
- updated_at           DATETIME DEFAULT NOW() ON UPDATE NOW()
- UNIQUE (reflection_id, suggestion_type, target_key)
- INDEX (status)
```

#### `reflection_action_log`（操作留痕）

```
reflection_action_log
- id            INT PK AUTO_INCREMENT
- suggestion_id INT NOT NULL FK -> reflection_suggestion.id
- reflection_id INT NOT NULL
- action        VARCHAR(16) NOT NULL   -- approved / rejected / auto_applied / reverted
- before_json   JSON NULL
- after_json    JSON NULL
- operator      VARCHAR(64) NULL       -- 管理员；自动调整写 system
- note          VARCHAR(255) NULL
- created_at    DATETIME DEFAULT NOW()
- INDEX (suggestion_id)
- INDEX (reflection_id)
```

#### `reflection_memory`（后续检索用的教训）

```
reflection_memory
- id            INT PK AUTO_INCREMENT
- reflection_id INT NOT NULL FK -> weekly_reflection.id ON DELETE CASCADE
- scope_type    VARCHAR(24) NOT NULL
- scope_key     VARCHAR(128) NOT NULL
- lesson_type   VARCHAR(32) NOT NULL
- direction     VARCHAR(16) NULL
- avg_residual  FLOAT NOT NULL DEFAULT 0
- sample_count  INT NOT NULL DEFAULT 1
- confidence    VARCHAR(8) NOT NULL
- last_round_id INT NULL
- created_at    DATETIME DEFAULT NOW()
- expires_at    DATETIME NULL
- UNIQUE (reflection_id, scope_type, scope_key, lesson_type)
- INDEX (scope_type, scope_key, created_at)
```

#### 现有表扩展

```
forecast_calibration
+ bias_cap FLOAT NOT NULL DEFAULT 0.2   -- EWMA 修正上限，自动微调时受限
```

### 15.9 流程

```mermaid
flowchart TD
    A[round_outcome 重算 / 周次关闭] --> B[数据完整度检查]
    B -- 不完整 --> B1[weekly_reflection: insufficient_data<br/>只提示缺什么]
    B -- 完整 --> C[加载该轮最新 talisman_forecast]
    C -- 无预测 --> C1[status: no_forecast]
    C -- 有预测 --> D[15.2 规则对比<br/>最高层/总符数/逐层/次数/耗时/失败]
    D --> E[15.3 规则归因<br/>生成 evidence_json]
    E --> F[生成建议<br/>默认 pending]
    F --> G{EWMA 微调闸门<br/>连续3周+高置信+回测不变差}
    G -- 通过 --> H[自动调整 alpha/bias_cap<br/>写 action_log]
    G -- 不通过 --> I[建议保持 pending]
    H --> J[Qwen 生成周报措辞<br/>失败则模板]
    I --> J
    J --> K[落库 weekly_reflection / attribution / suggestion / memory]
    K --> L[通知管理员]
    L --> M{管理员确认?}
    M -- 通过 --> N[写入名单/delta/参数<br/>写 action_log]
    M -- 驳回 --> O[status: rejected<br/>写 action_log]
    N --> P[更新 reflection_memory]
    O --> P
```

手动重跑：

- `POST /api/admin/reflection/run`，`force=true` 时即使 hash 相同也生成新版本；
- 新版本重新走一遍对比、归因、建议；旧的 pending 建议标记 `expired`，避免重复。

### 15.10 页面与接口

**页面**：

- "周后反思"列表：周次、属性、预测/实际最高层、总符数偏差、主因、建议待处理数；
- 详情页：
  - 对比卡片（最高层、总符数、耗时、失败次数）；
  - 逐层差异表（预测/实际符数、次数、耗时、残差）；
  - 归因卡片（主因/次因、置信度、证据字段可展开）；
  - 周报正文（Qwen/模板）；
  - 建议列表（通过/驳回、自动生效标记、操作日志）；
  - 反思记忆提示（同类属性历史低估/高估）。
- "未识别 Boss" 一键加入赛季名单；"高消耗漏配" 一键加入高消耗名单（都走待确认）。

**接口**：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/admin/reflection/run` | `{round_id, force?}` 手动触发/重跑 |
| `GET` | `/api/admin/reflection/list` | 按周列出反思 |
| `GET` | `/api/admin/reflection/{round_id}` | 某轮最新反思详情 |
| `POST` | `/api/admin/reflection/suggestions/{id}/approve` | 通过建议并写入 |
| `POST` | `/api/admin/reflection/suggestions/{id}/reject` | 驳回建议 |
| `GET` | `/api/admin/reflection/memory` | 按属性/层段查反思记忆 |

### 15.11 与现有模块的边界

- 反思**不修改** `talisman_forecast` 的历史记录；预测留档不变。
- Qwen 只写周报措辞，不参与对比、归因、建议和数值。
- 自动生效只限 EWMA 的 `alpha` / `bias_cap` 微调；其他建议必须管理员确认。
- 反思记忆只做提示和归因参考，不直接改预测数值；真正生效的修正是通过已批准的 delta/Boss/EWMA 变更进入模型。
- 所有变更必须可追溯：建议、通过/驳回、自动调整、回滚都在 `reflection_action_log`。

### 15.12 周报示例

```
S17-W08（风系）复盘
预测：最高 73 层，总符数 38 张，耗时 62.5 分钟，失败 3.5 次
实际：最高 72 层，总符数 44 张，耗时 65.0 分钟，失败 4.0 次

主要偏差：
- 总符数低估 6 张（+15.8%），集中在 70~72 层；
- 70 层预测 1 次 + 19 符，实际 1.5 次 + 15 符：少用 4 张符，多 2.5 分钟。

归因：
- 次数决策偏保守（中）：高层实际更愿意多打一次换符；
- 样本偏差（低）：参照样本最高只到 71 层，72 层属于外推。

建议：
- 下周同类 top2 属性优先评估 1.5 次方案（需确认）；
- 将「血影」加入高消耗名单（待确认）；
- 本周不调整 delta：单周偏差未达到连续 2 周门槛。
```

---

## 附录：现有实现参考

| 文件 | 作用 |
| --- | --- |
| `backend/app/models/abyss_round.py` | 周次、`week_key`、`element` |
| `backend/app/models/round_layer_info.py` | 层 → Boss / 次数 / 剩余血量 |
| `backend/app/models/talisman_loss.py` | 每人实际丢符层 |
| `backend/app/models/round_layer_config.py` | 每轮冻结的 Boss 血量与符伤害 |
| `backend/app/models/talisman_damage_chart.py` | 全局每层血量/比例默认值 |
| `backend/app/services/layer_config_service.py` | 生效配置解析、冻结快照 |
| `backend/app/services/calc_service.py` | 去符成绩计算，出成绩后冻结配置 |
| `backend/app/services/loss_stats_service.py` | 丢符矩阵、层信息、保存轮次信息 |
| `backend/app/services/talisman_loss_service.py` | 丢符提交、按轮名单 |
| `backend/app/core/config.py` | 环境变量配置风格，新增 `QWEN_*` 可沿用 |
| `frontend/src/views/admin/LossStats.vue` | 属性/Boss/次数的录入位置 |
| `frontend/src/router/index.js` | 新增 `/admin/forecast` 路由 |

---

## Agent 推断：layer_metrics 计算口径

Agent 提示词不再让模型反推血量/伤害。`backend/app/services/agent_forecast_service.py` 的
`_build_layer_metrics()` 会先把统一起始层（`ABYSS_STATS_START_LAYER`，默认 60）到 74 层
（`constants.STATS_LAYERS`）的下列数据算好并写入请求 JSON 的 `layer_metrics`：

| 字段 | 来源 |
| --- | --- |
| `boss_name` / `boss_canonical` | 本赛季该层最近一次录入的 `round_layer_info.boss_name`（原始名）；规范名来自赛季 Boss 名单匹配，未匹配时使用去括号后的原名 |
| `high_cost` / `high_cost_status` | 赛季 Boss 名单 `season_boss.is_high_cost` + `high_cost_status`；仅 `status=confirmed`、`is_active=true` 且两者均确认时 `high_cost=true` |
| `boss_hp` | 目标轮 `layer_config_service.get_effective_configs(db, round_id)`（本轮显式配置 → 同赛季前序轮 → 全局 `talisman_damage_chart`） |
| `talisman_damage` | 同上，直接取该层配置里的 `boss_hp × damage_ratio` |
| `d1_full_team` | 满员一次挑战伤害（100 人归一）。优先目标轮实测；缺失时用同属性历史周同层 `d1_mid` 的中位数；再缺失时用全部历史周同层中位数 |
| `d1_full_team_adjusted` | 高消耗层按 `d1_full_team × (1 - ABYSS_AGENT_HIGH_COST_DISCOUNT)` 折算（默认 -30%）；非高消耗等于 `d1_full_team` |
| `d1_source` | `measured`；或 `median_from_S17-W49`（仅一周贡献）；或 `median_from_N_weeks`；全部历史回退时带 `(all)` |
| `attempts_estimate` | `boss_hp / d1_full_team_adjusted`，保留 2 位小数；无法计算时为 `null` |
| `attempts_plan` | 按 `attempts_estimate` 映射：≤1 → `1次`，≤1.5 → `1.5次`，否则 `2次` |
| `remaining_hp` | 目标轮 `round_layer_info.remaining_hp`（单位：万），无实测时为 `null` |

D1 反推复用现有 `backend/app/services/talisman_forecast/d1_reverse.py`：

- 剩余血量 `R>0`：`D1 = max(0, (H - R - q*T) / a)`；
- 剩余血量为 0：按 `a=1/1.5/2` 给区间并取中点；
- 最终按 `100/N_history` 归一到 100 人。

请求 JSON 同时带 `layer_metrics_summary`（层数、缺失配置层数、缺失 D1 层数、实测层数、高消耗层）。
模型只负责基于这些数值选择每层打法与补符，不再自行做除法或反推。

> **2026-12-12 Boss 名单与高消耗折减（提示词 v9）**：
> - 请求 JSON 新增 `boss_roster`（本赛季 60 层及以上每层的 `layer` / `boss_name` / `boss_canonical` /
>   `high_cost` / 来源轮次）与 `boss_roster_note`（数据来源说明）。名字直接取
>   `round_layer_info.boss_name`，按层取最近一次非空记录，不生成或猜测名字；缺失时名单为空并附说明。
> - 高消耗标记直接读取赛季 Boss 名单 `season_boss` 的 `is_high_cost` + `high_cost_status`
>   （仅 `status=confirmed`、`is_active=true` 的名单行参与；`is_high_cost=true` 且
>   `high_cost_status=confirmed` 才生效）。
> - 命中高消耗的层在 `layer_metrics` 中带 `high_cost=true`、`high_cost_status`，并给出
>   `d1_full_team_adjusted`（`d1_full_team` 按低约 30% 折算，比例由
>   `ABYSS_AGENT_HIGH_COST_DISCOUNT` 配置，默认 0.3）；`attempts_estimate` / `attempts_plan`
>   基于折算后的伤害计算。
> - 提示词在线上 v8 基础上只追加「Boss 名单使用说明 + 高消耗折减规则」并发布 v9；v8 保留可回滚。

> **2026-12-11 统一起始层**：丢符统计、规则引擎（本周推断/逐层方案）与 Agent 推断统一从 60 层起
> （`ABYSS_STATS_START_LAYER`，默认 60）。
> - 丢符统计两张表只展示/合计 60 层及以上，60 层以下的丢符记录不参与合计、场均和各层次数；
> - 规则引擎的逐层方案从 60 层规划到最高层（最高 74 层），历史结果不回溯重算；
> - Agent 的 `layer_metrics` 只覆盖 60–74 层，历史样本中 60 层以下的逐层数据不再进入请求 JSON；
> - 时间口径保持原模型不变：50–55 层每层 1 分钟（低层固定 6 分钟）、56–60 层单次 1 分钟、
>   61 层及以后单次 2.5 分钟、1.5/2 次统一 5 分钟；
> - 已结算锁定轮次（1–15）的快照数据不重算、不改写。
