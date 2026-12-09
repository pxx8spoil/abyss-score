# abyss-score

《忍者必须死3》深渊家族成绩管理，前后端分离。

- `frontend/`：Vue 3 + Element Plus + Vite
- `backend/`：FastAPI + SQLAlchemy + MySQL
- `docs/`：符数推断等设计与说明

## 管理端鉴权

- `POST /api/admin/login`：校验 `ABYSS_ADMIN_PASSWORD`，签发带过期时间的 HMAC token。
- token 签名密钥为 `ABYSS_AUTH_SECRET`，有效期 `ABYSS_TOKEN_TTL_SECONDS`（默认 12 小时），均只从环境变量读取。
- 除登录、身份说明、队长可用的只读/填报接口外，`/api/admin/*` 需要 `Authorization: Bearer <token>`；下载链接允许 `?token=` 兜底。
- 配置模板见 `.env.example`。

## 符数推断

- 规则配置：`/admin/forecast/settings`（存 `forecast_settings` 表，带变更日志）。
- 推断记录：`talisman_forecast` 每条包含 `round_id / week_key / attribute_raw / attribute_norm / attribute_level / settings_snapshot / trigger / created_by / created_at / status`。
- 记录列表：`GET /api/admin/forecast/records?week_key=S16-W03&round_id=...`。
- 锁定期：`forecast_settings` 里的 `lock_enabled / lock_weekday / lock_hour / lock_minute` 控制（默认周五 21:00 后到下一轮切换前禁止 `POST /run`）。

### 大模型解释扩展点

当前只有规则解释器，不调用任何外部模型。扩展点位于
`backend/app/services/talisman_forecast/interpreter.py`：

- `ForecastInterpreter` 协议 + `RuleInterpreter` 实现；
- `get_interpreter(settings)` 负责选择实现；
- 配置开关 `forecast_settings.llm_enabled` 默认关闭；
- 将来接入 Qwen：实现同一协议，在 `get_interpreter` 中按配置返回即可，数值推断与解释保持解耦。
