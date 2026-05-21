5月19日更新
feat: 重构芳乃生活系统并升级记忆质量
- 拆分原本集中在 server.py 的后端逻辑，新增配置、路由、AI 客户端、社交话题、记忆、prompt、生活引擎等模块
- 引入真实生活系统 v1：每天生成 DailyPlan，并按真实时间推进 CurrentTask
- 保留 activity 兼容字段，使旧前端仍可正常读取当前活动
- 扩展 /api/state，新增 life 调试状态，暴露当天主线、当前任务、计划变更和触发事件
- 支持用户对当天计划的轻打断与明确计划变更，如跳过、缩短、延后、替换任务
- 将记忆存储从单一 yoshino_memory.json 拆分为 memory/ 下的 profile、conversation、life、delivery 多个 JSON 文件
- 保持旧记忆结构向后兼容，并自动迁移已有 user_facts
- 新增结构化记忆系统 profile_memories，支持记忆类型、权重、置信度、最近使用和待确认状态
- 将用户事实去重从关键词去重升级为轻语义去重
- 区分长期事实、偏好、情绪事件、关系进展和不确定信息
- 防止临时玩笑、假设或误解被永久写入确定记忆
- 更新 persona 输出协议，新增 plan_update 与 memory_updates 字段
