# novel_generation_v2 使用说明

## 1. 项目用途

本项目用于根据章节大纲自动生成网文章节，并在生成过程中完成：

- 大纲校验
- 多模型路由调用
- 章节审核与润色
- 角色状态提取与持久化
- 伏笔追踪
- 质量门槛拦截

主入口文件：

- chapter_generator_v2.py：章节生成主流程
- test_optimized_system.py：回归测试脚本
- core/llm_client.py：模型路由与调用
- config/settings.py：运行参数与阈值配置

## 2. 环境准备

建议在项目目录内使用虚拟环境运行。

```bash
cd /home/ubuntu/novel_generation_v2
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 3. 环境变量配置

项目会自动从项目根目录的 .env 加载配置。

常用模型密钥：

- FOURSAPI_KEY：4sapi 平台密钥
- DEEPSEEK_API_KEY：DeepSeek 密钥
- CHERRYIN_API_KEY：Cherry Studio / CherryIn 密钥
- QWEN_API_KEY：阿里千问兼容接口密钥
- LOCAL_API_URL：本地 OpenAI 兼容接口地址，默认是 http://127.0.0.1:1234/v1

常用运行参数：

- NOVEL_ENABLE_CACHE：是否启用缓存，默认 true
- NOVEL_CACHE_TTL_HOURS：缓存有效期，默认 24
- NOVEL_LLM_TIMEOUT_SECONDS：模型超时秒数，默认 90
- NOVEL_CHAPTER_REVIEW_PASS_SCORE：审核通过分，默认 90
- NOVEL_CHAPTER_FINAL_QUALITY_SCORE：最终质量门槛，默认 84
- NOVEL_CHAPTER_REVIEW_ROUNDS：初稿审核轮数
- NOVEL_CHAPTER_POST_POLISH_ROUNDS：润色后复审轮数
- NOVEL_CHAPTER_RESCUE_ATTEMPTS：最终抢救轮数
- NOVEL_CHAPTER_TARGETED_REDRAFT_SCORE：触发定向重写的低分阈值，默认 70
- NOVEL_CHAPTER_TARGETED_REDRAFT_ATTEMPTS：定向重写尝试次数
- NOVEL_CHAPTER_FAIL_ON_QUALITY_GATE：最终不过线时是否拒绝写入正式章节，默认 true
- NOVEL_STATE_HISTORY_KEEP：状态历史保留数量
- NOVEL_RUNTIME_DIR：运行时目录
- NOVEL_LOG_DIR：日志目录
- NOVEL_LOG_FILE：日志文件路径
- NOVEL_CACHE_DIR：缓存目录

## 4. 模型调整方法

模型路由定义在 core/llm_client.py 的以下两个配置中：

- SmartLLMClient.MODEL_ROUTING：主模型路由
- SmartLLMClient.FALLBACK_ROUTING：回退模型路由

当前任务类型包括：

- DRAFT：初稿生成
- REVIEW_FREE：轻量审核
- REVIEW_STRICT：严格审核
- POLISH：润色
- STATE_EXTRACT：正文状态提取
- STATE_UPDATE：状态修复
- QUALITY_CHECK：改稿质检

路由格式示例：

```python
TaskType.DRAFT: ("4sapi", "gemini-3-flash-preview", 0.72)
```

含义分别是：

- provider：平台名
- model：模型名
- temperature：默认温度

如果你要切换模型，优先改 core/llm_client.py 中的 MODEL_ROUTING 和 FALLBACK_ROUTING。

建议调整原则：

- 初稿模型优先高吞吐、较强结构执行力
- 审核模型优先稳定、低温度
- 润色模型优先低温度、短响应延迟
- 状态提取模型优先 JSON 稳定性

## 5. 命令运行

### 5.1 运行测试

```bash
cd /home/ubuntu/novel_generation_v2
.venv/bin/python test_optimized_system.py
```

### 5.2 生成章节

```bash
cd /home/ubuntu/novel_generation_v2
.venv/bin/python chapter_generator_v2.py 1 3
```

注意：

- 这里的 1 和 3 是章节号，不是数组索引
- 范围是闭区间，也就是会处理第 1、2、3 章

### 5.3 自定义运行时目录

```bash
cd /home/ubuntu/novel_generation_v2
NOVEL_RUNTIME_DIR=/data/novel_runtime .venv/bin/python chapter_generator_v2.py 10 12
```

### 5.4 禁用缓存运行

```bash
cd /home/ubuntu/novel_generation_v2
NOVEL_ENABLE_CACHE=false .venv/bin/python chapter_generator_v2.py 5 5
```

## 6. 生成结果目录

默认重要输出如下：

- json_file/chapter_text：正式章节正文
- json_file/chapter_status：章节状态、拒稿记录、状态快照
- runtime/logs 或 NOVEL_LOG_DIR：运行日志
- ~/.cache/novel_generation_v2 或 NOVEL_CACHE_DIR：调用缓存

章节状态相关文件：

- current_state.json：当前最新状态快照
- character_state.sqlite3：SQLite 状态库
- hooks.json：伏笔追踪数据
- chapter_<n>_state.json：指定章节状态快照
- chapter_<n>_rejected.txt：未通过最终质量门槛的草稿

## 7. 关键行为说明

### 7.1 状态恢复

如果 current_state.json、hooks.json 或 character_state.sqlite3 损坏，系统现在会自动：

- 隔离损坏文件为 .corrupt.<时间戳>
- 跳过损坏数据
- 用可用状态继续运行

这意味着单个脏文件不会阻断整批章节生成。

### 7.2 已存在章节的处理

如果目标章节正文文件已经存在，批处理会：

- 跳过该章节的正文生成
- 尝试从 SQLite 或 JSON 状态文件同步状态
- 如果该章节状态 JSON 损坏，会自动隔离损坏文件并继续后续章节

### 7.3 质量门槛

生成流程不是只出初稿，而是会经历：

- 初稿生成
- 确定性规则校验
- 严格审核与回修
- 润色
- 润色后复审
- 最终规则校验
- 低分时终极抢救

若最终仍低于 NOVEL_CHAPTER_FINAL_QUALITY_SCORE，且 NOVEL_CHAPTER_FAIL_ON_QUALITY_GATE=true，则不会写入正式章节目录。

## 8. 常见调整项

### 8.1 调低最终门槛

```bash
export NOVEL_CHAPTER_FINAL_QUALITY_SCORE=80
```

### 8.2 增加终极抢救次数

```bash
export NOVEL_CHAPTER_RESCUE_ATTEMPTS=2
```

### 8.3 增加定向重写次数

```bash
export NOVEL_CHAPTER_TARGETED_REDRAFT_ATTEMPTS=2
```

### 8.4 调整缓存目录

```bash
export NOVEL_CACHE_DIR=/home/ubuntu/cache/novel_generation_v2
```

## 9. 故障排查

### 9.1 提示 provider 缺少环境变量

检查 .env 或当前 shell 中是否配置了：

- FOURSAPI_KEY
- DEEPSEEK_API_KEY
- CHERRYIN_API_KEY
- QWEN_API_KEY

### 9.2 章节未写入正式目录

优先检查：

- 是否触发最终质量门槛拦截
- chapter_status 目录下是否生成了 chapter_<n>_rejected.txt
- 日志中是否出现最终质量分不足

### 9.3 状态文件频繁被隔离

说明上次运行留下了损坏 JSON 或损坏 SQLite 文件。当前版本会自动隔离，但建议进一步检查：

- chapter_status 目录中 .corrupt 文件的来源
- 是否有外部脚本手工改写状态文件
- 是否在运行中途强制中断进程

### 9.4 模型调用正常但输出质量差

优先检查：

- core/llm_client.py 的 DRAFT 和 POLISH 路由是否合适
- config/settings.py 中的质量阈值是否过高
- 大纲本身是否缺少 opening_state、closing_hook、plot_beats 等关键字段

## 10. 推荐操作顺序

```bash
cd /home/ubuntu/novel_generation_v2
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python test_optimized_system.py
.venv/bin/python chapter_generator_v2.py 1 3
```

如果要先验证单章，推荐这样跑：

```bash
cd /home/ubuntu/novel_generation_v2
.venv/bin/python chapter_generator_v2.py 23 23
```

## 11. 本次修复后的新增特性

- 批处理现在按章节号范围运行，避免命令行参数与数组索引错位
- 同名角色状态会自动合并，不再无限堆叠
- 损坏缓存会自动清理
- 损坏状态 JSON、hooks.json、SQLite 会自动隔离并恢复运行
- 已存在章节对应的损坏状态文件不会阻断后续批处理
- LLM 缓存键现在区分 provider 和 model，避免跨平台误命中