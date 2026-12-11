"""推断用的固定口径。"""
from app.core.config import settings

LAYERS = list(range(settings.ABYSS_LAYER_MIN, settings.ABYSS_LAYER_MAX + 1))

# 统计与推断统一起始层（默认 60）：统计页、层信息表、Agent layer_metrics 与历史样本都从这里开始。
STATS_START_LAYER = max(int(settings.ABYSS_LAYER_MIN), int(settings.ABYSS_STATS_START_LAYER))
STATS_LAYERS = [layer for layer in LAYERS if layer >= STATS_START_LAYER]

# 本季口径：最高只规划到 74 层
FORECAST_MAX_LAYER = 74
FORECAST_LAYERS = [l for l in LAYERS if l <= FORECAST_MAX_LAYER]

DEFAULT_PARTICIPANTS = 100
DEFAULT_TALISMANS_PER_PERSON = 1
DEFAULT_MAX_FAILURES = 5
# 目标：上限仍是 5 次，但希望用满 4 次、留 1 次不用
DEFAULT_TARGET_DEATHS = 4

# 时间模型：50 层起到高层起点之前，单次按普通低层耗时（1 分钟）；
# 只有超过 high_layer_start（默认 60）的层，单次才按 2.5 分钟计。
LOW_LAYER_START = 50
LOW_LAYER_MINUTES = 1.0
BASE_LOW_LAYER_MINUTES = (settings.ABYSS_LAYER_MIN - LOW_LAYER_START) * LOW_LAYER_MINUTES
# Agent 从 STATS_START_LAYER 起统计时，低层固定耗时需覆盖 50..STATS_START_LAYER-1。
STATS_BASE_LOW_LAYER_MINUTES = max(
    0.0, (STATS_START_LAYER - LOW_LAYER_START) * LOW_LAYER_MINUTES
)
MAX_TOTAL_MINUTES = 60.0
DEFAULT_HIGH_LAYER_START = 60

# 次数 -> 耗时（分钟）/ 额外失败次数
TIME_MINUTES = {1.0: 2.5, 1.5: 5.0, 2.0: 5.0}
FAILURE_COUNT = {1.0: 0.0, 1.5: 0.5, 2.0: 1.0}

# 最后进场预留：默认沿用 1 次挑战的耗时，保证第 5 次仍有时间进场
DEFAULT_RESERVE_LAST_ATTEMPT_TIME = TIME_MINUTES[1.0]

# 每赛季前 N 轮不参与参考
FIRST_N_ROUNDS_EXCLUDED = 3

# 参照桶停止阈值
N_EFF_STOP = 4.0
SHRINK_K = 5.0
DECAY = 0.98
EDIT_DISTANCE_THRESHOLD = 0.75

# 时间衰减尺度（周）
TIME_DECAY_WEEKS = 12.0

RULE_VERSION = "rule-v0.1"

# 匹配权重
MATCH_WEIGHT = {
    "same_season_same_attr": 1.0,
    "same_season_same_level": 0.8,
    "other_season_same_attr": 1.0,
    "other_season_same_level": 0.8,
    "global": 0.6,
}


def forecast_layers(max_layer: int = FORECAST_MAX_LAYER) -> list[int]:
    """可配置最高层下的推断层范围。"""
    return [l for l in LAYERS if l <= int(max_layer)]


def base_low_layer_minutes(
    low_start: int = LOW_LAYER_START,
    low_minutes: float = LOW_LAYER_MINUTES,
) -> float:
    """低层固定耗时：(深渊起始层 - 低层起点) × 每层耗时，最低 0。"""
    return max(0.0, (settings.ABYSS_LAYER_MIN - int(low_start)) * float(low_minutes))


def time_minutes_map(
    deep_minutes: float = TIME_MINUTES[1.0],
    multi_minutes: float = TIME_MINUTES[1.5],
) -> dict[float, float]:
    """次数 -> 耗时（分钟），1.5/2 次共用 multi_minutes。"""
    return {1.0: float(deep_minutes), 1.5: float(multi_minutes), 2.0: float(multi_minutes)}


def layer_time_minutes_map(
    layer: int,
    high_layer_start: int = DEFAULT_HIGH_LAYER_START,
    high_layer_minutes: float = TIME_MINUTES[1.0],
    multi_minutes: float = TIME_MINUTES[1.5],
    low_minutes: float = LOW_LAYER_MINUTES,
) -> dict[float, float]:
    """按层返回次数 -> 耗时。

    只有「超过 high_layer_start」的层，1 次才按 high_layer_minutes（2.5 分钟）；
    high_layer_start 及以下（如 56–60 层）1 次仍按普通单层耗时 low_minutes。
    1.5 / 2 次仍共用 multi_minutes，不受该阈值影响。
    """
    single = (
        float(high_layer_minutes)
        if int(layer) > int(high_layer_start)
        else float(low_minutes)
    )
    return {1.0: single, 1.5: float(multi_minutes), 2.0: float(multi_minutes)}


def top2_to_top1_threshold(rules: dict | None = None) -> int | None:
    """三个 top2 折算 top1 开关 -> 生效阈值。

    多个开关同时开启时取最小阈值（1 -> 2 -> 3）；全关返回 None。
    未传 rules 时保持历史默认：3 个及以上折算。
    """
    if not rules:
        return 3
    if rules.get("top2_one_to_top1"):
        return 1
    if rules.get("top2_two_to_top1"):
        return 2
    if rules.get("top2_three_to_top1", True):
        return 3
    return None
