# Project Structure

这份结构说明对应重构后的 `D:\1sora\life`。划分原则是按系统能力边界组织，而不是按文件类型组织。

```text
D:\1sora\life
├─ src\
│  └─ yoshino_life\
│     ├─ app\
│     │  ├─ server.py
│     │  ├─ routes.py
│     │  └─ context.py
│     ├─ ai\
│     │  ├─ client.py
│     │  └─ prompts.py
│     ├─ life\
│     │  ├─ engine.py
│     │  ├─ orchestrator.py
│     │  └─ story_data.py
│     ├─ memory\
│     │  ├─ store.py
│     │  ├─ quality.py
│     │  ├─ search.py
│     │  └─ vector.py
│     ├─ delivery\
│     │  └─ pending.py
│     ├─ media\
│     │  ├─ image\
│     │  │  ├─ judge.py
│     │  │  ├─ prompt.py
│     │  │  ├─ jobs.py
│     │  │  └─ client.py
│     │  └─ voice\
│     │     └─ service.py
│     ├─ social\
│     │  └─ topics.py
│     └─ config.py
├─ web\
│  ├─ index.html
│  └─ life_debug.html
├─ data\
│  ├─ memory\
│  ├─ social_cache.json
│  └─ ai_chat_log.csv
├─ assets\
│  ├─ avatars\
│  ├─ backgrounds\
│  ├─ character_refs\
│  ├─ persona\
│  └─ voice_refs\
├─ output\
│  ├─ generated_images\
│  ├─ generated_voice\
│  ├─ debug\
│  └─ tmp_docx_render\
├─ integrations\
│  ├─ gpt_sovits\
│  └─ yuyin\
├─ android-app\
├─ scripts\
├─ skills\
├─ tests\
├─ README.md
├─ NEXT.md
├─ PROJECT_STRUCTURE.md
├─ pytest.ini
└─ requirements-vector.txt
```

## Source Areas

`src/yoshino_life/app/` 是 Flask 应用边界。`server.py` 创建 app、engine、memory 和 vector runtime，`routes.py` 只处理 HTTP 接口与前端文件服务，`context.py` 保存运行时共享上下文。

`src/yoshino_life/ai/` 是 AI 调用边界。`client.py` 封装模型调用、视觉描述和 prompt debug 日志，`prompts.py` 构建聊天、主动消息、计划判断、日程生成等提示词。

`src/yoshino_life/life/` 是生活系统核心。`engine.py` 管情绪、天气、时间和世界状态，`orchestrator.py` 管日程、计划变更和未来约定，`story_data.py` 保存模板事件与生活素材。

`src/yoshino_life/memory/` 是记忆系统。`store.py` 负责 JSON 持久化和记忆写入，`quality.py` 控制记忆质量，`search.py` 做文本检索与对话文本格式化，`vector.py` 是向量记忆旁路实验。

`src/yoshino_life/delivery/` 是待投递消息边界。当前主要逻辑仍在 `app/routes.py` 内，`pending.py` 先作为后续收束位置。

`src/yoshino_life/media/` 是芳乃如何使用媒介能力。图像能力拆为判断、prompt、任务和外部客户端；语音能力在 `voice/service.py` 中封装 ASR/TTS、语音设置和 GPT-SoVITS 启动。

`src/yoshino_life/social/` 是社交话题抓取和缓存。

`src/yoshino_life/config.py` 是统一路径和配置中心。运行路径通过 `PROJECT_ROOT` 推导，避免依赖当前工作目录。

## Runtime Areas

`web/` 放前端页面。根路由 `/` 服务 `web/index.html`，`/debug/life` 服务 `web/life_debug.html`。

`data/` 放运行数据。`data/memory/` 是 profile、conversation、life、delivery、voice settings 等 JSON 状态；`social_cache.json` 和 `ai_chat_log.csv` 也归在这里。

`assets/` 放静态资产。头像、角色参考图、背景图、persona 文本和语音参考音频都在这里。

`output/` 放生成物和调试产物。图片、语音、prompt debug、临时渲染文件都不再混在项目根目录。

`integrations/` 放外部服务或外部包。`gpt_sovits/` 和 `yuyin/` 都属于外部能力，本项目只通过配置和客户端调用它们；这些目录体积较大，仓库只提交说明文件，不提交外部项目本体和模型文件。

## Run And Test

默认测试：

```powershell
python -m pytest -q
```

向量记忆旁路工具：

```powershell
python -m tests.test_memory_vector --rebuild
python -m tests.test_memory_vector "我喜欢什么天气"
```

启动主服务：

```powershell
python -m src.yoshino_life.app.server
```

手动启动 GPT-SoVITS：

```powershell
.\scripts\start_gpt_sovits_api.ps1
```
