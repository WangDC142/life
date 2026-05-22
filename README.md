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

  5月21日更新
  feat: 优化芳乃记忆系统与主动消息连续性
- 将 summaries 改为原始对话记录，移除 memory_summary 依赖
- 为主动消息生成加入相关对话上下文，减少重复播报感
- 收紧 profile_memories 写入门槛，停止更新旧 user_facts
- 优化 daily_memories 生成提示，保留更具体的关系记忆锚点
- 修正生活计划变更的目标任务解析
- 调整芳乃人设表达，增强热恋期亲密感并减少自我否定式害羞
  
- feat: 简化对话记忆并优化连续上下文
- /api/init 返回最近服务端对话历史，前端可在新设备恢复聊天气泡
- summaries 固定保留最近 150 条原始 turn，不再参与压缩删除
- daily_memories 改为跨天生成昨日关系记忆，放宽内容长度并保留原始对话
- 移除 poll 中随机触发的对话压缩，降低轮询负担
- prompt 固定注入最近 8 条连续对话，语义检索只补充更早相关记忆
- 主动消息上下文加入最近连续对话，减少重复开新话题
