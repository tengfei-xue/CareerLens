# 公开 Markdown 快照、分块与定位验证（阶段 3 首个工作包）

这是正式业务包 `cr_core.sources` 的本地采集能力，不依赖 S0 探针；fetch/verify 的本地产物不表示 SourceVersion 已入库或发布。采集 CLI 不连接数据库、MinIO、Embedding、模型或任务图；后续独立的入库入口与真实 DB 验证见 [SOURCE_PUBLICATION](SOURCE_PUBLICATION.md)。

最新真实复验（2026-10-22，S3-LIVE-SOURCE-02 R1）：架构师使用现有源码及runtime的一次性主机网络进程，取得固定commit README的6395字节/5块；原CLI fetch、禁网verify、独立全部引用/偏移校验及Windows取回产物后的离线verify均exit0，结论 **PASS_WITH_FOLLOW_UP**，见 [真实来源证据](validation/S3-LIVE-SOURCE-02.md)。Windows直连与现有CR桥接网络仍失败，未修网络或部署worker；早先S3-LIVE-SOURCE-01的BLOCKED及186项合成回归保留其历史范围，不作为本次重跑。

## 来源与采集契约（LangGraph v2，FastAPI v3）

- 接受既有 LangGraph 固定提交 Markdown 和下列经审查的固定文档。拒绝分支、短 SHA、查询、片段、凭据、自定义端口和未获准的仓库或文档。LangGraph 中文路径采用规范 UTF-8 percent encoding。
- FastAPI 仅允许完整 40 位 commit 下 `docs/en/docs/**/*.md`，使用 `github-raw-markdown-v3`，不接受 README、其他路径、查询参数或未固定版本。路径由目录段白名单校验。许可为 [MIT](https://github.com/fastapi/fastapi/blob/master/LICENSE)。
- React 使用 [React README](https://github.com/react/react/blob/89d7b2b4afda0e557dca094fa571779259e853db/README.md)，许可为 [MIT](https://github.com/react/react/blob/89d7b2b4afda0e557dca094fa571779259e853db/LICENSE)。
- Spring Boot 使用 [Spring PetClinic 示例 README](https://github.com/spring-projects/spring-petclinic/blob/500158f732419217507c7656904b8e6aa1bcc0d6/README.md)，许可为 [Apache-2.0](https://github.com/spring-projects/spring-petclinic/blob/500158f732419217507c7656904b8e6aa1bcc0d6/LICENSE.txt)。这两份资料需要经现有发布入口入库后，才可作为面试准备引用。
- 首个真实来源选用 LangGraph `README.md`，遵循其 MIT 许可证；后续验证记录保留确切 commit 和来源链接。白名单不是对仓库每一文件授权的保证；新增来源需先确认读取/保留权利，保存的上游内容不提交到本仓库。
- 只下载指定文件，不 clone、不执行外部代码、不递归读取 Markdown 链接。正文（包括指令、脚本示例）始终作为字节/文本数据。
- 禁止所有重定向；不读取代理环境变量，不发送身份凭据、不保存请求或响应头。DNS 返回的全部地址必须为公网；拒绝私网、回环、链路本地、元数据、保留及 IPv6 转换地址。实际 TCP 固定到已验证 IP，TLS 用原主机名与系统 CA 校验证书，避免 DNS 重绑定。
- 默认连接/TLS 5 秒、每次读取 5 秒、正文总时长 30 秒、最大 2 MiB，最多 2 次尝试。连接/读取超时、连接重置和不完整读取可有限退避重试；DNS、TLS、HTTP 状态、策略、大小和编码错误不重试。每次尝试重新校验 DNS。系统 DNS 查询使用操作系统 resolver 的超时策略。
- 仅接收 HTTP 200、`text/plain` / `text/markdown`、未压缩严格 UTF-8；声明其他 charset、非法 UTF-8 或超限立即失败。不移除 BOM、不改 CRLF、不做 Unicode 规范化。错误使用稳定代码，不回显 URL 凭据或响应正文。
- `github-raw-markdown-v2` 拒绝所有 `Transfer-Encoding`（包括 chunked、重复头及 TE+Content-Length），仅支持 Content-Length 或连接关闭定界。错误码 `unsupported_transfer_encoding`，不重试。只提供 chunked 的服务器不兼容；不尝试回退或改用其他地址。原因是标准库 chunked 内部对长度行、扩展和 trailers 的多次读取不受单次 `read1` 前后的 deadline 约束。拒绝后正文每次最多一次底层读取，以剩余正文时间和读取超时的较小值限制；正文 deadline 在响应头解析完毕后开始。响应头解析仍受逐次读取超时及标准库头数量/行长上限约束，不承诺整个请求总 deadline。
- 已保存的 v1 快照仍可离线校验和导入；新采集必须使用 v2，避免旧配置标识掩盖修复后的 framing 行为。

## 快照与后续接入

`acquire_markdown(url, AcquisitionConfig(...))` 返回有明确类型的 `Snapshot`：独立 `raw: bytes` 和 `SnapshotMetadata`。元数据记录 request/final URL、UTC 获取时间、仓库身份、路径、固定 commit、原始 SHA256、字节数、采集配置及版本。固定 SHA 的 raw 请求成功是本连接器的版本依据，不从分支推测 commit；不宣称 SHA256 是来源真实性签名。

`save_snapshot(snapshot, root)` 每次新建时间+UUID 目录，以排他创建方式写 `snapshot.bin` 和 `snapshot.json`；不使用来源路径拼接本地路径，不覆盖已有文件。`load_snapshot(run)` 对保存的配置、URL/身份、大小、哈希、UTF-8 再验证；磁盘中断留下的未完成目录不能通过验证。正式 S3 对象键、workspace/source_version ID 与数据库事务发布由后续 [存储适配入口](SOURCE_PUBLICATION.md) 接入现有封存规则，空间内检索仍未实现。

## CLI 使用

从仓库根目录执行（保持现有 `uv.lock`）：

```sh
uv run --locked python -m cr_core.sources.cli fetch https://raw.githubusercontent.com/langchain-ai/langgraph/a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md
# 成功时输出 run_dir；从保存文件离线重新验证：
uv run --locked python -m cr_core.sources.cli verify .local/markdown/<run_dir>
# 可选：分块字符上限及输出父目录；每次仍新建目录，禁止覆盖
uv run --locked python -m cr_core.sources.cli fetch <allowed-url> --max-chars 1200 --output-root .local/markdown
```

默认 `.local/markdown/` 已由现有 `.gitignore` 忽略；自定义输出目录由操作者负责保留/忽略。成功目录包含独立 `snapshot.bin`、`snapshot.json`、`chunks.json`、`verification.json`。fetch 保存后**重新从磁盘加载**快照/chunks、验证全部定位及全文覆盖后才返回成功。verify 不联网、不重写产物，不信任上次 verification 标志。失败返回非零退出码与安全错误码；fetch 另排他写入 `failure-<UUID>.json`，不记录输入 URL 中可能存在的凭据；失败落盘不可用时仍 stderr 返回失败。

## 分块和 locator 契约

- `MarkdownConfig` 固定 `parser_version=lossless-utf8-v1`、`chunker_version=line-window-v1`，保存 `max_chars`（默认 1600，范围 2–16000）。优先在窗口内最后一个 LF 后结束，超长行按 Unicode code point 截断，不拆开 CRLF；最多 20000 chunks，超过时明确失败。不解析完整 AST，允许切开标题/代码围栏，不执行代码。
- 拼接所有 chunks 必须逐字还原全文，包括空行、BOM、中文、emoji、组合字符、末尾换行/无换行；不 trim、合并重复段落或做规范化。空文件零 chunks，纯空白内容仍保留；后续正式 DB 适配须处理现有非空正文约束，不能直接把本地结果视为已发布业务 chunk。
- `MarkdownLocator` 固定仓库身份、路径、真实 commit、原始快照 SHA256 和 chunk UTF-8 SHA256。行号 1 起始、两端包含；字符/字节偏移分别按 Python code point/原始 UTF-8，0 起始、右端不包含。LF（含 CRLF 的 LF）为换行；孤立 CR 和 Unicode 分隔字符仍作为正文。行范围包含片段实际占用的字符，片段在 LF 后结束不会多算下一空行。
- `verify_saved_locator(run, locator, quoted_text)` 从独立保存的原始字节重新恢复引文，校验快照、来源身份、commit/path、范围、字符/字节一致性、行号、chunk 哈希和逐字引文；任何错配失败，不搜索第一个同文段落、不跳转新版本。`verify_bundle` 额外校验 ordinal、全文无遗漏/重叠、配置与确定性边界。
- 分块器输出纯输入 DTO，本身不创建 `SourceVersion` / `Chunk` 数据库行；正式发布由独立存储入口显式绑定 workspace/source_version 并执行封存事务。哈希证明相对于给定快照的一致性，不是可抵抗“同时替换全部快照、元数据与 locator”的签名，也不证明引文支持某个结论。

离线测试使用明确标注的固定合成 fixture（含测试用 SHA），网络响应为测试替身；不作为 live 获取通过的证据。

## 任务 A 实际验证（2026-10-20）

- `uv run --locked pytest tests/test_source_acquisition.py -q`：74 passed。
- `uv run --locked ruff check packages/core/src/cr_core/sources tests/test_source_acquisition.py` 和同范围 `ruff format --check`：通过；`git diff --check` 通过。
- `git ls-remote https://github.com/langchain-ai/langgraph.git HEAD` 实际返回 `a24fc97778fca67cfac4cd3fc63e508ee1d29f59`；随后用该完整 SHA 请求 README，不把 HEAD 分支名当作版本。
- live 请求返回 `read_failure`，额外受限诊断中四个已校验公网 IP 均出现超时/连接中断；未获取原文、未生成成功快照。失败记录保存在忽略目录 `.local/markdown/live-task-a-failure.json`。网络失败不以 fixture 成功替代。

## 任务 B 实际验证（2026-10-20）

- `uv run --locked pytest tests/test_source_acquisition.py tests/test_markdown_locators.py -q`：174 passed，包含 CLI fixture fetch → 落盘 → 重新加载 → locator 校验，以及独立字节/行号 oracle、多种篡改拒绝和固定 fixture 的离线 verify。
- `uv run --locked ruff check packages/core/src/cr_core/sources tests/test_source_acquisition.py tests/test_markdown_locators.py` 与同范围 `ruff format --check`：通过；`git diff --check` 通过。
- 另用固定合成 fixture 生成 `.local/markdown/offline-fixture/20261020-220803-cb2e32218bc940f59cd56e673a688ad6`，实际执行 `uv run --locked python -m cr_core.sources.cli verify <该目录>`：退出码 0，8 chunks 校验通过；其 `aaaa…` commit 是测试标识，此项严格属于离线验证。
- 真实 CLI fetch 请求上述 LangGraph README、commit `a24fc97778fca67cfac4cd3fc63e508ee1d29f59`，退出码 1，错误 `read_failure`；记录 `.local/markdown/failure-e1b09dcf604c40d38434848cf3f6b0d4.json`。没有得到原始字节/content hash 或可用于 live 定位校验的 chunk，**live 获取及定位验证未通过**。当前网络阻塞保留，未使用代理/其他来源绕过策略、未扩大白名单、未用 fixture 伪造成功。

以上为首批交付记录：阶段 1 限定门禁通过；阶段 2 已有限收口；阶段 3 首个工作包代码与离线校验完成但真实链路受网络阻塞；阶段 4 尚未开始。随后授权的正文超时修复见下文，正式存储适配和最新状态见 [SOURCE_PUBLICATION](SOURCE_PUBLICATION.md)；检索、研究图、报告和 Web 仍未实现。

## 后续任务 A：正文总超时修复（2026-10-20）

通过真实 socket pair + 标准库 HTTPConnection/HTTPResponse 复现旧实现：body_timeout=0.1s、read_timeout=0.08s，chunk extension 每 0.02s 到达时单次 read1 仍持续到整个扩展结束才报告 body_timeout。修复选择上述 v2 framing 收窄，拒绝 TE 后才允许正文读取；旧快照保留 v1 标识，仍可离线验证，新请求不接受旧采集策略。

`uv run --locked pytest tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py -q`：185 passed。真实 socket 回归覆盖慢速 chunk 元数据立即拒绝、各类 TE/TE+CL 拒绝、正常长度/连接关闭定界、截断、慢速普通正文 deadline 及连接/响应清理；这些仅为合成本地 HTTP，不是公网 TLS 成功证据。同范围 Ruff check、format --check 和 `git diff --check` 均通过。
