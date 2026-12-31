# ADR-0003：混合检索基线与不可变定位

日期：2026-10-19。状态：S0 小集合机制通过；产品质量与容量待验证。

## 决策与实测

保留 PostgreSQL/pgvector。jieba 0.42.1、关闭 HMM，完整保留英文/点分/下划线标识符，附加 camel/snake 子词；入库与查询使用同一函数。关键词为 simple tsvector + GIN；查询词 OR 召回，和 cosine 向量各取 10 条，RRF(k=60) 融合。原文不被分词文本替换。

本地 CPU 使用 FastEmbed 0.9.0 / ONNX Runtime 1.31.0，模型为量化 `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`，384 维，Qdrant ONNX 仓库 revision `faf4aa4225822f3bc6376869cb1164e8e3feedd0`，模型文件哈希固定在 embedding.lock.json。下载公开权重，推理离线进行，没有向推理服务发送任何资料。模型上限为 128 tokens，本次短片段可用；长源码不能直接照搬，应另测切分和模型选择。不绑定最终生产 Embedding。

24 段合成资料、18 条查询（中/英/标识符各 6），包括过期版本与其他空间诱饵。精确向量/词法/融合的 Recall@10、MRR@10、nDCG@10 在这个容易的小集合均为 1.0。标注只有一个开发者、每查询单个目标、没有保留集，也没有 Reranker，因此不作为 EVALUATION 的 100 查询质量门禁或泛化证据。

SQL 在 LIMIT 前包含 workspace 和 active version 过滤；空权限空间无结果。另强制执行计划走 HNSW，并测试 iterative_scan 设置与过滤查询；不能把强制计划冒烟测试当作 ANN 在真实规模上的召回/性能结果。没有因此引入 Elasticsearch。

## 定位约定

- 引用固定 source_version、原文 SHA256、chunk SHA256、路径；代码额外固定 commit 与符号。测试 commit 为明确标注的合成标识，不冒称真实 GitHub commit。
- 行号从 1 开始、两端包含；字符偏移为 Python Unicode code point，0 起始、右端不包含；字节偏移为原始 UTF-8、0 起始、右端不包含。保留 CRLF，避免 UTF-16/UTF-8 索引混用。
- 引用解析校验保存定位、版本、哈希、路径/commit、原文字符与字节切片及行范围，不跟随 active_version 跳到新内容。
- 中文路径、emoji、CRLF、代码多行片段经 PostgreSQL JSONB 往返；新版本激活后旧引用仍可解析。改错版本、路径、commit、符号、偏移、行号、空间或原文时拒绝。

这里只验证合成 Markdown/代码快照的保存与定位，不宣称 PDF/OCR/HTML/Tree-sitter 解析器、远程永久链接、S3 删除链路或语义引用支持性已通过。稳定定位不等于原文充分支持结论。
