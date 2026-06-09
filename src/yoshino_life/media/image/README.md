# Image Media Module

这个目录承载“芳乃系统如何使用图像能力”，不承载真正的生图后端。真正生成图片的外部项目仍然通过配置里的 `IMAGE_API_BASE_URL` 访问，可以放在 `integrations/`，也可以完全独立于本仓库运行。

## 目录职责

```text
src/yoshino_life/
├─ media/
│  ├─ image/
│  │  ├─ judge.py              # 判断芳乃是否要发图
│  │  ├─ prompt.py             # 构建生图提示词
│  │  ├─ jobs.py               # 本项目里的图片任务状态、投递、回填
│  │  └─ client.py             # 调用外部生图服务的薄客户端
```

## 文件说明

### `judge.py`

判断层入口。它回答“此刻芳乃是否应该发图”，而不是负责生成图片。

当前公开入口：

- `judge_yoshino_photo(ctx, ...)`：调用独立的 image judge AI，判断是否发图。
- `normalize_image_judgement(ctx, result)`：清洗 judge AI 返回的 JSON。
- `reference_paths_for_policy(reference_policy)`：根据参考策略找到可用参考图。
- `build_photo_caption(...)`：为图片投递生成简短说明。

### `prompt.py`

提示词层入口。它回答“如果要发图，应当把当前生活上下文变成什么图像 prompt”。

当前公开入口：

- `_build_image_prompt(ctx, ...)`：生成英文图像 prompt，供外部生图服务使用。
- `_build_image_prompt_cn(ctx, ...)`：生成中文调试 prompt，方便观察视觉意图是否丢失。
- `_build_image_judge_prompt(ctx, ...)`：生成发图判断 AI 的输入 prompt。
- `translate_image_prompt(prompt_cn)`：保留的翻译辅助能力。

这些函数当前沿用旧测试中的私有命名，后续可以在稳定后改为无下划线的公共 API。

### `jobs.py`

任务编排层。它回答“如何把一次发图意图变成可追踪、可回填、可投递的任务”。

当前主要入口：

- `submit_yoshino_photo_task(ctx, ...)`：提交异步图片任务，写入本项目可理解的 job 元数据。
- `harvest_image_jobs(image_jobs)`：轮询外部任务状态，下载完成图片，并把 job 标记为 `ready` 或 `failed`。
- `generate_yoshino_photo(ctx, ...)`：同步生成图片的旧路径，仍保留用于兼容。

目前 `jobs.py` 也暂时保留了部分 prompt 私有 helper，这是为了先完成安全搬家，避免在结构重排时同时重写业务逻辑。之后可以逐步把这些 helper 内聚到 `prompt.py`。

### `client.py`

外部服务客户端。它只关心 HTTP 协议，不理解芳乃的生活系统。

当前主要入口：

- `ImageAPI`：访问兼容 OpenAI image API 与本项目 async image task API 的轻量客户端。
- `ImageAPIError`：统一包装外部请求错误。

如果未来更换生图后端，应优先改这里或新增另一个 client，而不是让 `routes.py`、`life_engine.py` 直接接触外部服务协议。

## 与外部项目的边界

- `media/image/`：本项目拥有的图像业务逻辑，包括判断、prompt、任务元数据、投递回填。
- `integrations/image_backend/`：可选的外部生图项目代码副本，负责真正跑模型、队列、缓存和图片生成。
- `IMAGE_API_BASE_URL`：两者之间的连接点。

判断公式：

> 删除这个目录后，芳乃不知道“什么时候发图、发什么图、如何投递结果”，这是 `media/image/`。
> 删除外部后端后，只是图片生成服务无法响应，这是 `integrations/` 或仓库外服务。

## 推荐导入方式

旧的根目录 `image_service.py` 和 `imageapi.py` 已经移除。新代码应导入：

```python
from src.yoshino_life.media.image.jobs import submit_yoshino_photo_task
from src.yoshino_life.media.image.judge import judge_yoshino_photo
from src.yoshino_life.media.image.client import ImageAPI
```
