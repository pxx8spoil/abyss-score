"""SQLAlchemy ORM 模型，共 9 张表（无 users 表，无登录）。"""
from app.models.squad import Squad
from app.models.member import Member
from app.models.season import Season
from app.models.abyss_round import AbyssRound
from app.models.battle_report import BattleReport
from app.models.talisman_loss import TalismanLoss
from app.models.talisman_damage_chart import TalismanDamageChart
from app.models.abyss_result import AbyssResult
from app.models.member_nickname_log import MemberNicknameLog
from app.models.round_layer_info import RoundLayerInfo
from app.models.round_layer_config import RoundLayerConfig
from app.models.squad_roster_snapshot import SquadRosterSnapshot
from app.models.season_strength_delta import SeasonStrengthDelta, SeasonStrengthDeltaLog
from app.models.high_cost_boss import HighCostBoss
from app.models.season_boss import SeasonBoss, SeasonBossMergeLog
from app.models.round_outcome import RoundOutcome
from app.models.talisman_forecast import TalismanForecast, TalismanForecastFeedback
from app.models.forecast_settings import ForecastSettings, ForecastSettingsLog
from app.models.attribute_tier_config import AttributeTierConfig, AttributeTierConfigLog
from app.models.round_attribute_log import RoundAttributeLog
from app.models.round_edit_audit_log import RoundEditAuditLog
from app.models.agent_forecast import AgentForecast, AgentModelConfig, AgentPromptTemplate

__all__ = [
    "Squad",
    "Member",
    "Season",
    "AbyssRound",
    "BattleReport",
    "TalismanLoss",
    "TalismanDamageChart",
    "AbyssResult",
    "MemberNicknameLog",
    "RoundLayerInfo",
    "RoundLayerConfig",
    "SquadRosterSnapshot",
    "SeasonStrengthDelta",
    "SeasonStrengthDeltaLog",
    "HighCostBoss",
    "SeasonBoss",
    "SeasonBossMergeLog",
    "RoundOutcome",
    "TalismanForecast",
    "TalismanForecastFeedback",
    "ForecastSettings",
    "ForecastSettingsLog",
    "AttributeTierConfig",
    "AttributeTierConfigLog",
    "RoundAttributeLog",
    "RoundEditAuditLog",
    "AgentModelConfig",
    "AgentPromptTemplate",
    "AgentForecast",
]
