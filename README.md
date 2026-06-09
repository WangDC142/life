## 当前项目结构

项目已按功能区重构，源码集中在 `src/yoshino_life/`，运行数据、静态资产、生成物和外部服务分别拆出：

- `src/yoshino_life/app/`：Flask 服务入口、路由和运行上下文
- `src/yoshino_life/ai/`：AI 客户端和 prompt 构建
- `src/yoshino_life/life/`：生活引擎、日程编排、生活素材
- `src/yoshino_life/memory/`：记忆读写、质量控制、文本/向量检索
- `src/yoshino_life/media/image/`：发图判断、图像 prompt、图片任务、外部生图客户端
- `src/yoshino_life/media/voice/`：语音设置、ASR/TTS、GPT-SoVITS 启动封装
- `src/yoshino_life/social/`：社交话题抓取和缓存
- `web/`：聊天页和生活调试页
- `data/`：运行状态、记忆 JSON、社交缓存
- `assets/`：头像、角色参考图、背景图、persona、语音参考
- `output/`：生成图片、生成语音、prompt debug、临时渲染输出
- `integrations/`：外部 GPT-SoVITS 与 yuyin 语音包；仓库只提交说明文件，外部项目和模型文件保留在本地
- `tests/`：业务测试与向量记忆工具

更完整的目录说明见 [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md)。

## 运行方式

启动主服务：

```powershell
python -m src.yoshino_life.app.server
```

默认地址：

- 主聊天页：`http://localhost:5000/`
- 生活调试页：`http://localhost:5000/debug/life`

手动启动 GPT-SoVITS：

```powershell
.\scripts\start_gpt_sovits_api.ps1
```

## 测试

默认测试会忽略 `integrations/`、`output/`、`data/` 等非业务测试目录：

```powershell
python -m pytest -q
```

向量记忆旁路工具：

```powershell
python -m tests.test_memory_vector --rebuild
python -m tests.test_memory_vector "我喜欢什么天气"
```

## 当前边界

图像能力分为两层：`src/yoshino_life/media/image/` 负责芳乃系统如何判断、构建 prompt、提交和回填图片任务；真正的生图后端通过 `IMAGE_API_BASE_URL` 访问，可以作为外部服务独立运行。

语音能力当前集中在 `src/yoshino_life/media/voice/service.py`，外部 GPT-SoVITS 项目放在 `integrations/gpt_sovits/`，yuyin/Vosk 语音包放在 `integrations/yuyin/`。

## 历史更新

6月3日更新
feat: 简化 daily_planner 日程流并移除固定主线系统

* 当前核心结构为 5 个 AI 协作：芳乃扮演 AI、主动消息 AI、计划变更 AI、判断生图 AI、日程制定 AI
* 后端保留世界状态与生活节奏：时间、天气、学校日、心情、压力、精力、当前任务和外部生图投递
* 记忆层作为数据库使用：`daily_memory -> daily_memories` 记录关系/对话总结，`self_memory -> self_memories` 记录芳乃自己的生活事件纪要
* `daily_planner` 主导每日完整日程，学校日只硬固定 `school_morning 08:00-12:00` 和 `school_afternoon 14:00-17:00`
* `12:00-14:00` 午饭和午休不再固定为 `lunch_school`，交给 AI 根据天气、状态和约定自由安排
* future commitments 由计划变更 AI 写入，到期后交给日程制定 AI 安排；后端只做保存、校验和 fulfilled 标记
* 今日 `plan_update` 会叠加在 AI 日程上：按 `target_task_id` 替换/标记原任务块，沿用原任务时间，不做全局时间重排
* 调试页已移除旧主线/线程 UI，`/api/debug/life` 保留日程来源、planner reason 和 validation errors 以追踪 AI 日程状态

6月1日更新
feat: 接入未来约定系统，支持跨日计划承诺

* 新增 future_commitments 持久状态，用于记录用户和芳乃约定的未来事项
* plan_judge 支持创建、改期和取消未来约定，并在 prompt 中注入当前待履行约定列表
* 当天 build_today() 生成日程时会自动注入到期约定，并在成功放入任务后标记 fulfilled
* 支持按日期和任务槽位取消约定；同一 slot_hint 的未履行约定会被新约定覆盖，方便处理“明天改后天”这类改期
* /api/state 和 /api/debug/life 的 life 调试状态会暴露 future_commitments 与 pending_commitments
* 今日临时 plan_update 仍在最后应用，因此当天用户临时改口会覆盖到期约定

5月19日更新
feat: 重构芳乃生活系统并升级记忆质量

* 拆分原本集中在 server.py 的后端逻辑，新增配置、路由、AI 客户端、社交话题、记忆、prompt、生活引擎等模块
* 引入真实生活系统 v1：每天生成 DailyPlan，并按真实时间推进 CurrentTask
* 保留 activity 兼容字段，使旧前端仍可正常读取当前活动
* 扩展 /api/state，新增 life 调试状态，暴露当天主线、当前任务、计划变更和触发事件
* 支持用户对当天计划的轻打断与明确计划变更，如跳过、缩短、延后、替换任务
* 将记忆存储从单一 yoshino\_memory.json 拆分为 memory/ 下的 profile、conversation、life、delivery 多个 JSON 文件
* 保持旧记忆结构向后兼容，并自动迁移已有 user\_facts
* 新增结构化记忆系统 profile\_memories，支持记忆类型、权重、置信度、最近使用和待确认状态
* 将用户事实去重从关键词去重升级为轻语义去重
* 区分长期事实、偏好、情绪事件、关系进展和不确定信息
* 防止临时玩笑、假设或误解被永久写入确定记忆
* 更新 persona 输出协议，新增 plan\_update 与 memory\_updates 字段

  5月21日更新
feat: 优化芳乃记忆系统与主动消息连续性

* 将原始对话记录命名为 turns，移除 memory\_summary 依赖
* 为主动消息生成加入相关对话上下文，减少重复播报感
* 收紧 profile\_memories 写入门槛，停止更新旧 user\_facts
* 优化 daily\_memories 生成提示，保留更具体的关系记忆锚点
* 修正生活计划变更的目标任务解析
* 调整芳乃人设表达，增强热恋期亲密感并减少自我否定式害羞
* feat: 简化对话记忆并优化连续上下文
* /api/init 返回最近服务端对话历史，前端可在新设备恢复聊天气泡
* turns 固定保留最近 150 条原始 turn，不再参与压缩删除
* daily\_memories 改为跨天生成昨日关系记忆，放宽内容长度并保留原始对话
* 移除 poll 中随机触发的对话压缩，降低轮询负担
* prompt 固定注入最近 8 条连续对话，语义检索只补充更早相关记忆
* 主动消息上下文加入最近连续对话，减少重复开新话题
* 5月22日更新
* feat: 接入芳乃发照片功能并优化角色提示词
* 新增 ImageAPI 业务封装，支持芳乃在聊天和主动消息中发送图片
* 扩展前端气泡、历史恢复和 pending 消息，支持展示芳乃侧图片
* 增加图片生成配置、本地图片目录和静态访问路由
* 优化生图提示词为日系视觉小说 CG 风格，并改用英文 prompt 提升稳定性
* 增加完整 AI prompt 调试日志，便于排查幻觉和上下文污染
* 清理污染记忆，停止常驻喂入 emotional\_event，加入用户纠正优先规则
* 简化 yoshino\_persona，降低纯文字回复延迟和 prompt 负担



  5月23日更新

  feat:优化提示词上下文并接入异步发图

  \- 将芳乃发照片改为异步任务，聊天先返回文字，图片完成后通过轮询补发

  \- 为图片任务增加 pending/ready/failed 状态、历史回填和跨端恢复支持

  \- 优化图片提示词与照片标题识别，修正庭院、作业、天空等场景优先级

  \- 大幅压缩 system prompt，移除常驻画像、待确认信息、相关记忆和过往日子区块

  \- 将连续对话改为同日 60 分钟窗口，并扩充到最近 12 条

  \- 简化 persona 表达规则，减少重复复述和主语误判

  \- 为相关记忆检索结果补充来源标记，便于后续调试

  \- 更新本地记忆与投递状态数据


  向量记忆旁路实验

  - 安装实验依赖：`pip install -r requirements-vector.txt`
  - 首次运行会下载本地中文向量模型 `BAAI/bge-small-zh-v1.5`
  - 重建索引：`python -m tests.test_memory_vector --rebuild`
  - 查询记忆：`python -m tests.test_memory_vector "我喜欢什么天气"`
  - 向量索引保存在 `data/memory/qdrant/`，仅供调试，不参与芳乃当前聊天 prompt

## 设计原则：专门的 AI 做专门的判断

后续重构遵循“后端少判断、AI 分工明确”的原则：

- 回复生成、计划更新、记忆抽取、图片意图等判断尽量拆给专门的 AI/专门的调用端点。
- 后端主要负责收集上下文、调用对应 AI、校验结构、落盘和投递结果。
- 不在后端继续堆大量关键词判断、人格判断或复杂业务猜测；确实需要兜底时保持小而透明。
- 调试信息要能追溯：哪个 AI 给了什么结果，后端只是如何应用它。

## 5月31日更新

feat: 接入主动消息 Judge AI 并压缩提示词成本

- 新增 `proactive_judge` 独立判断端点，先判断芳乃此刻是否应该主动开口，再交给扮演 AI 生成实际消息。
- `/api/poll` 增加轻量预筛选和动态冷却，避免每 30 秒都调用主动判断 AI。
- 生活事件拆分为候选与提交两步：只有主动消息真正生成并投递后，才推进生活线程和记录事件。
- `proactive_judge` 可在没有候选生活事件时基于想念、话题余韵或空闲时段主动开口，同时仍保留 pending/图片投递优先。
- 精简扮演 AI persona 输出协议，移除废弃的 `will_message_user` 和 `plan_update` 字段，主动消息不再由扮演 AI 改计划。
- 为主动判断使用更短上下文：当前时段摘要、今日任务表、最近 3 条连续对话和最多 3 条偏向将臣原话/关系记忆的向量记忆。
- 保持 chat 路径的计划变更仍由 `plan_judge` 独立处理，生图仍由 `image_judge` 独立处理。
