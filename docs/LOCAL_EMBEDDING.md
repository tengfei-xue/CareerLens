# 阶段 3：正式本地 Embedding 契约

> 当前状态（2026-12-14）：embedding 后端完全由配置决定，不需要改代码或迁移。远程向量只保留 Jina，SiliconFlow 向量 preset 与 `auto` 已移除。`CR_EMBEDDING_PROVIDER=jina|local`：`jina` 为 `jina-embeddings-v5-text-small`（1024 维，查询/文档分别使用 `retrieval.query` / `retrieval.passage`），`local` 为下文 384 维 ONNX（`CR_RESEARCH_MODEL_DIR`）。未设置 provider 时：有 `JINA_API_KEY`（或 `CR_EMBEDDING_API_KEY`）用 Jina，否则用 `CR_RESEARCH_MODEL_DIR` 的本地模型，都没有则任务以 `model_unavailable` 失败。`CR_EMBEDDING_MODEL`、`CR_EMBEDDING_DIMENSION`、`CR_EMBEDDING_ENDPOINT`、`CR_EMBEDDING_PROXY`、`CR_EMBEDDING_API_KEY` 可覆盖 preset，worker 通过 `infra/compose.embedding.yaml` 获得这些变量。主机无法直连 `api.jina.ai` 时（例如开发服务器 TLS 被重置），设置 `CR_EMBEDDING_PROXY` 指向可出网的 HTTP 代理；该代理只作用于向量请求。迁移 `0092_dimension_free_embeddings` 起 `chunk_embeddings.vector` 为不定长 `vector`，触发器校验每行维度等于所属模型登记的维度。更换模型或维度会产生新的模型 ID：旧版本向量（包括历史 SiliconFlow 4096 维向量）保留，但不会被新模型检索，需要重新发布来源。

复用 ADR-0003/S0 已验证的本地权重，不导入 spikes、不重新下载、不调用付费服务。适配器 `cr_core.sources.embedding.LocalEmbedding(Path(...))` 只读取调用方明确指定的本地目录，缺失/哈希错配明确失败。正式包携带独立 `embedding.lock.json`：模型 `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`，仓库 `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q`，revision `faf4aa4225822f3bc6376869cb1164e8e3feedd0`，输出 384 维；五个文件（权重、config、tokenizer、tokenizer_config、special_tokens_map）的 SHA256 从原锁继承，全部加载前校验。

正式依赖锁定 ONNX Runtime 1.31.0、tokenizers 0.23.3、NumPy 2.5.4，与既有 Python 3.13/S0 版本兼容。直接加载 CPU ONNX 和已验证 tokenizer，避免引入带下载入口的 FastEmbed；没有升级已有依赖。新增传递依赖随 uv.lock 固定，适配器不使用其中的 hub 网络能力。CPU 两线程，三输入 int64，输出 last_hidden_state，逐 token mean pooling、L2；窗口归一化后按原始 code point 数加权平均，再 L2。模型、revision、文件/运行库/输入处理和聚合策略整体生成 `embedding-v1:<SHA256>` 配置身份。

## 上限与完整覆盖

实测真实 ONNX：512 个输入 token 可推理，513 因位置嵌入长度失败。tokenizer_config 的 model_max_length=512，但 max_length=128；ADR/S0 的 128 是句向量适用预算，并非物理容量。正式适配器采用 **128 tokens（含特殊 token）**，关闭 tokenizer 的截断和 padding。不会将 1600 字符 chunk 直接截断送入模型。

保持现有 Markdown chunk/bundle 与 locator 不变。每个非空白 chunk 进一步切成连续、不重叠的原始子串窗口：先测完整剩余子串，超限时按 code point 二分选择候选，再重新验证其真实 token 数；不依赖 token 数严格单调，也不承诺窗口最大化。不切断 CRLF，保存每个窗口文本、token 数和原始路径/commit/hash/字符/字节/行 locator。拼接窗口必须恰好恢复原 chunk；均值聚合每个原始字符恰好参与一次，原始定位不会被索引文本替换。每次构建上限 100000 窗口，超限拒绝。

混合文档的纯空白 chunk 沿用已验收发布策略：不入 DB/Embedding，但完整快照/bundle 保留，ordinal 不重排。窗口依赖 tokenizer 内建规范化和词表，保留原文覆盖不代表模型能理解所有符号、emoji、超长标识符或文本细节；聚合也可能稀释局部语义。这里只证明输入没有静默丢弃，不保证真实检索质量。

查询为非空白、无 NUL 的字符串，最多 512 code points 且最多 128 tokens；超过任一限制明确拒绝，不截断或用部分查询替代。每个窗口/查询/聚合向量均验证维度=384、有限数值、非零范数，再归一化。推理错误不返回部分成功结果。适配器不接收数据库连接，调用方必须在短授权事务结束后、正式发布事务之前推理。

## 本轮真实验证（2026-10-21）

使用既有 `.local/embedding-model` 中的文件，未下载权重；锁哈希全部通过。测试进程显式启用真实本地模型测试，同时阻断 socket.connect，默认回归不联网。合成模型替身单独命名 `SyntheticEmbedding`，其配置带 `test_double` 标识；不能据此宣称真实推理通过。

```powershell
$env:CR_LOCAL_EMBEDDING_DIR = (Resolve-Path .local/embedding-model).Path
uv run --locked pytest tests/test_source_embedding.py tests/test_markdown_locators.py tests/test_source_keywords.py -q --tb=short --junitxml=.local/embedding-adapter/tests.xml
uv run --locked ruff check
uv run --locked ruff format --check
```

128 passed，0 skipped；Ruff/格式通过。真实模型测试覆盖长中文/emoji/CRLF 的多窗口、逐窗口原文恢复、查询超限、384 维有限输出，以及 512/513 物理边界。实际原始 token 数、窗口数和完整配置 ID 记录在忽略的 XML 属性中。没有 CR_LOCAL_EMBEDDING_DIR 时真实模型测试明确 skipped/UNVERIFIED，不将合成替身通过算成真实模型验收。其他测试验证 LF/CRLF、重复正文/末尾无换行、完整字符/字节覆盖、空白查询、维度/NaN/Inf/零向量、缺文件/损坏和推理失败。

本小任务只交付正式适配器/输入契约，尚不代表向量已持久化或完成混合检索。四阶段：1 限定技术验证通过；2 骨架有限收口；3 推进本地向量输入适配，真实公网/MinIO、完整研究图/报告/Web 仍未验收或实现；4 未开始。
