"""推断用的固定口径。"""
from app.core.config import settings

LAYERS = list(range(settings.ABYSS_LAYER_MIN, settings.ABYSS_LAYER_MAX + 1))

# 本季口径：最高只规划到 74 层
FORECAST_MAX_LAYER = 74
FORECAST_LAYERS = [l for l in LAYERS if l <= FORECAST_MAX_LAYER]

DEFAULT_PARTICIPANTS = 100
DEFAULT_TALISMANS_PER_PERSON = 1
DEFAULT_MAX_FAILURES = 5

# 时间模型：50-55 层每层 1 分钟；56 层起 1/1.5/2 次分别为 2.5/5/5 分钟
LOW_LAYER_START = 50
LOW_LAYER_MINUTES = 1.0
BASE_LOW_LAYER_MINUTES = (settings.ABYSS_LAYER_MIN - LOW_LAYER_START) * LOW_LAYER_MINUTES
MAX_TOTAL_MINUTES = 60.0

# 次数 -> 耗时（分钟）/ 额外失败次数
TIME_MINUTES = {1.0: 2.5, 1.5: 5.0, 2.0: 5.0}
FAILURE_COUNT = {1.0: 0.0, 1.5: 0.5, 2.0: 1.0}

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
