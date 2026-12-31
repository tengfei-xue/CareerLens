# DeepSeek 真实结构化输出补测

真实模型实验：2026-10-19；完整本地补充回归：2026-10-20（Asia/Shanghai）。范围：补齐 S0 真实模型验证，不进入 S1，不发送私人资料。

**结果：内联 Schema 的 Beta strict 工具输出连续 3 次通过；原生 json_schema 和原始嵌套引用 Schema 的失败全部保留。** 可采用已验证适配器继续后续开发准备；不声称 DeepSeek 普通 JSON Output 等于严格结构输出。

## 实际输入与授权

- 用户指定 DeepSeek、https://api.deepseek.com、deepseek-flash、累计不超过 3 元。
- 使用本机已存在的 DEEPSEEK_API_KEY 环境变量；没有保存密钥到源码、命令参数、日志或结果。
- 固定合成文本：`必须熟悉 Python 和 PostgreSQL；LangGraph 经验优先。`
- 预期：Python/PostgreSQL=required，LangGraph=preferred；每项保留准确原文及 source_version=s0-jd-v1。unknowns 的措辞不用于声称事实正确。
- 实际 GET /models 返回 deepseek-flash 与 deepseek-v4-pro，只调用用户指定模型。
- 首轮 18:11:32–18:11:38；内联补测 18:13:21–18:13:26。模型响应只提供别名；文档版本映射 DeepSeek-V4.1-Flash-1017，不是不可变权重核验。

## 真实实验结果

| 实验 | 次数 | 实际结果 | 决策 |
| --- | --- | --- | --- |
| 普通 Chat Completions + response_format=json_schema | 1 | HTTP 400：This response_format type is unavailable now | 不沿用原始通用请求 |
| Beta strict 工具 + Pydantic 原始 $defs/$ref | 3 | HTTP 200、finish_reason=tool_calls；字段不符合嵌套模型，3/3 Pydantic 拒绝 | 保留不兼容案例，不伪造通过 |
| Beta strict 工具 + 等价内联 Schema | 3 | 3/3 Pydantic、原文引用、term/priority 预期校验通过 | 采用内联适配器，仍强制客户端验证 |
| max_tokens=1 截断 | 1 | HTTP 200、finish_reason=length；客户端拒绝 | 不把半截 JSON 或缺失工具输出发布为结果 |

`strict=true` 下原引用 Schema 的真实响应出现 text/type/source_quote/exact_quote 等非约定字段；没有将它们映射为正确字段来让测试通过。内联变换来自同一个 Pydantic 模型，所有必填字段、枚举、类型与禁止额外字段规则保持。

失败/成功原始脱敏证据：[deepseek-live.json](../spikes/s0/results/deepseek-live.json)、[deepseek-inline-live.json](../spikes/s0/results/deepseek-inline-live.json)。仅保存请求、输出数据、usage、错误及请求 ID，不保存请求头、密钥或隐藏推理。

## 预算与费用

共 8 次生成请求，7 个 HTTP 200 的总 usage 为输入 2698、输出 919 tokens。按官方当日高峰价并将全部输入按缓存未命中计算，**有 usage 部分的保守估算为 0.012748 元**。首个 400 没有 usage，费用未知；未调用账户余额或账单接口，因此没有声称这是全部实扣费用。

发送前按输入字节上界加余量、600/1 的明确输出上限、5 倍高峰价预留，累计 **0.708220 元**，包括失败/未知调用，低于授权 3 元。首轮上限 5 次；发现具体引用兼容性问题后追加最多 3 次等价 Schema 验证，沿用同一预算台账，没有重置预算。无自动重试，不调用搜索/抓取或真实工具。

模型价格可能变化；这些数字只针对本次实际读取的[官方人民币价格页](https://api-docs.deepseek.com/zh-cn/quick_start/pricing)。预算预留是本地保守控制，不是平台账单审计或跨所有协议的数学计费保证。

## 代码与本轮本地测试

- [structured.py](../spikes/s0/s0_probe/structured.py)：DeepSeek max_tokens/thinking/strict 工具请求、等价内联 Schema、严格结果解析；只解析数据，不执行工具。
- [probe_deepseek.py](../spikes/s0/probe_deepseek.py)：固定服务域名、授权开关、请求/输出上限、持久化预算预留、真实结果记录，无自动重试。
- [test_deepseek.py](../spikes/s0/tests/test_deepseek.py)：错误工具、缺失/多工具、截断、坏结构、Schema 等价、请求次数/预算/输入输出上限。
- [test_deepseek_evidence.py](../spikes/s0/tests/test_deepseek_evidence.py)：离线重新校验实际捕获的成功与失败输出，不产生 API 费用。
- 本轮结果：[deepseek-local.xml](../spikes/s0/results/deepseek-local.xml)，**31 passed / 1 skipped**。跳过的是未单独启用的通用供应商 live 探针；DeepSeek 的真实调用由独立脚本执行，不能把该 skip 当成 DeepSeek 没有运行，也不能删除或改写 skip 为通过。

2026-10-20 已完成完整本地回归：**63 passed / 1 skipped**，220.59 秒；5 项已捕获 DeepSeek 响应证据测试全部通过。命名空间、正常数据库重启、空库重复迁移三个独立探针也通过。最新结果见 [run.json](../spikes/s0/results/run.json) 与 [s0-completion.json](../spikes/s0/results/s0-completion.json)，旧 44/1 全量结果已先保存在 [历史目录](../spikes/s0/results/history/2026-10-20-before-full-regression)。

历史阻碍：此前申请启动项目内 127.0.0.1:55432 测试库时，自动审批代理因其配置的 gpt-5.6-luna 无可用账户返回 404，操作未执行。该错误属于审批流程，不是 DeepSeek 模型配置错误。2026-10-20 当前执行权限下已成功启动并完成回归；本轮没有触发该错误，也未改审批配置。已保存的三份模型证据和预算台账 SHA256 均与补跑前一致，没有新增模型请求或预算预留。测试后已停止项目 PostgreSQL，保留数据。

## 复现与后续

不付费的当前回归（从 spikes/s0 运行）：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_structured.py tests/test_deepseek.py tests/test_deepseek_evidence.py -q -p no:cacheprovider --tb=short
```

真实实验命令为 `python probe_deepseek.py --authorized` 及 `python probe_deepseek.py --authorized --inline-schema`。本机已保存证据且已耗尽本次设定的 8 次请求额度，脚本会拒绝重复覆盖或超次调用；不要删除预算台账来重复花费。今后要扩展 live 集合，应先明确追加范围，继续累计预算并使用新证据文件。

LLM 可用性缺口已补齐到本次短合成 JD 的范围。语义事实正确率、长源码、复杂任务输出 Schema、供应商拒答表现、通用 Schema 支持仍未验证；不以三次小样本宣称这些通过。技术决策见 [ADR-0005](adr/0005-deepseek-strict-inline-schema.md)。

S0 限定技术门禁已通过；下一步仍是等待用户确认 [S1 任务范围与验收](NEXT_STAGE.md)，不自动创建账户系统、前端页面或完整业务 Agent。
