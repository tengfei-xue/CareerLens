# F2-0 Single Job Diagnostic Contract — Revision 1

日期：2026-11-12。依据：用户总体通过 F2-0，并明确批准以下三项修订后进入开发。
本文固化当前单岗位闭环；既有 PRD 的平台愿景不作为本阶段扩展授权。

## 1. 定位与不变边界

帮助准备 AI / 后端岗位的个人求职者，把一份 JD 与本次选择的个人事实逐项对照，
得到可追溯、承认未知的诊断与少量有价值的下一步行动。

核心数据流：JD + Personal Facts → Requirement Extraction → Evidence Matching
→ Diagnostic → Action Suggestions。核心用户路径：Input → Requirement Review
→ Diagnostic Result → Next Actions。

JD 只能证明招聘文字；个人事实只能证明用户的自述；技术资料只能支持技术机制。
缺少材料不等于不会，阅读不等于实践，引用完整性不等于语义正确性。
一份 JD、1–12 条个人事实，冻结稳定 ID、规范化文本及摘要；技术来源可选。
Memory 只通过用户显式选择后复制入快照，历史报告不跟随 Memory 修改。

## 2. 本次三项修订（覆盖原报告对应规则）

### 2.1 行动质量替代数量门槛

删除“至少 3 条”以及“不足 3 条就 blocked”的约束。通常保持少量行动，
最多展示 5 条优先行动；允许 0、1、2 条。每条必须有明确 Requirement、
Evidence Basis、为何现在做、具体动作和可观察的完成材料。禁止凑数、重复改写
或无依据地要求补技能。0 条时解释本次为何没有值得建议的额外行动。
材料充分且没有显著缺口是有效结果；也可建议整理已有实践证据，但不得凭空制造任务。

### 2.2 诊断状态只表示覆盖与可用性

| outcome | 含义 |
| --- | --- |
| complete | 本次确认的全部要求得到有效评估；抽取范围完整；引用和结果可用 |
| partial | 至少一项评估可用，但抽取范围或要求评估覆盖不完整，明确列出限制 |
| blocked | 没有任何可安全使用的要求评估，说明输入/处理阻断及补充方式 |

Unknown、材料缺口、学习型证据、矛盾或模糊要求，若均被显式评估，
本身不导致 partial / blocked。Action 数量、Gap 数量不参与 outcome 计算。
blocked 不得成为“未发现缺口”的替代说法。坏引用/非法结构直接拒绝，
不能把损坏结果包装成可发布 blocked。执行失败、费用 UNKNOWN 和诊断 outcome
是不同维度；接入现有 task/run 终态需要后续兼容设计，不直接改旧状态机。

### 2.3 Minimal UX / Information Architecture Contract

下列是四个逻辑页面职责，不要求四条路由，不定义布局、配色、组件或动效。

| 阶段 | 用户任务 / 内容职责 | 进入与退出条件 |
| --- | --- | --- |
| Input | 粘贴单份 JD，输入/选择个人事实，检查自述属性；可补技术资料 | 有合法 JD 和至少一条事实后形成冻结输入；来源 URL 不必填 |
| Requirement Review | 对照 JD 原文检查要求、强弱及模糊项；修正、拆分、排除误抽取项并解释排除 | 所有候选有处理结果，确认具体 revision；模糊项可保留 Unknown 后确认 |
| Diagnostic Result | 按要求查看匹配材料、解释、引用、自述/不足/冲突和覆盖限制；区分结果 outcome 与运行状态 | 只分析已确认且摘要相符的 Review；展示 complete / partial 的可用结果；blocked 展示原因与返回入口 |
| Next Actions | 查看少量有依据的优先行动及完成材料，回看其 Requirement 和 Evidence Basis | 可为结果页的一区域；0 条显示解释；不要求勾选/完成行动才能结束诊断 |

修改 JD 或个人事实后必须形成新输入快照，旧 Review 确认失效；
修改要求后形成新 Review revision，旧报告保持绑定旧版本，不静默更新。
排除项保留原始引用与理由，不允许用排除隐藏未审查要求。
部分抽取可明确确认有限范围，但最终 outcome 不能因此宣称覆盖全部 JD。
返回补充材料与查看证据是核心路径；报告历史中心、侧栏信息架构重构不在本阶段。

## 3. 各步契约

| 步骤 | 输入 | 输出及硬校验 | Unknown / 成功标准 |
| --- | --- | --- | --- |
| Input snapshot | 单 JD、个人事实 | 稳定 job/fact ID、原文、自述状态、origin、摘要 | 不独立认证能力；冻结后可 JSON 回读且摘要相等 |
| Requirement extraction / review | JD 快照 | requirement_id、normalized/original_text、category、priority、extraction_status、JD span；Review revision、确认状态、排除理由 | 不把 familiar 升级 expert；每项原文精确回读；抽取 complete 是范围声明，语义覆盖需质量评测 |
| Evidence matching | 确认要求、事实快照 | 每要求至多一份 assessment，完整时恰好一份；relation、support_level、fact IDs、解释、Unknown | 无资料保持 absent；个人事实不进入外部 chunk 表 |
| Diagnostic | Review、assessments | 逐要求 finding、覆盖统计、outcome、Unknown、headline | 按覆盖计算 outcome；矛盾/未知可作为完整评估结果 |
| Next Actions | 诊断和证据 | 0–5 条，requirement IDs、evidence IDs、原因、动作、完成材料、优先级 | 数量独立于状态；0 条须解释；语义相关性需要人工质量评测 |

relation：direct_practice_claim / related_practice_claim / learning_or_exposure_only /
unclear_user_claim / no_relevant_fact / conflicting_facts。support_level：
self_reported / insufficient / absent / conflicting。明确自述的技能缺口写在解释和
原文证据中，本版不另加未定义的 explicit_user_gap 枚举。

finding position：relevant_practice_claim / related_practice_claim / learning_only /
evidence_gap / evidence_conflict / requirement_ambiguous。禁止 fit_score、录用概率、
passed/failed 或把个人陈述当独立验证的掌握结论。

JobTextEvidence 使用冻结 job.text 的 Unicode 码点、左闭右开字符位置与一基行号，
不是 UTF-16 offset；换行规范化后定位，原文 span 不裁剪。PersonalFactEvidence
回读 fact_id、statement、excerpt、evidence_status、origin 和同一快照摘要。
可选 TechnicalSourceEvidence 必须复用授权来源版本/chunk/locator/hash 的真实回读；
未接入前不得接受模型自造的技术引用。JD/facts 不伪装成 source chunk。

## 4. 复用与新增的实际边界

已核对：research/planning.py 的 JobInput / ProfileFact / bounded_text 可复用
文本规则，但 ProfileInput.source_urls 强制 1–3，不可直接充当本契约输入。
research/report.py 固定 research-report-v1，外部 citation 引用真实 chunk；
model_planning/model_v2/SQL consent、seal、publication 有版本白名单。
因此 input_snapshot/body_json 只是潜在容器复用，尚不意味着新 schema 可直接发布。

后续执行可复用任务、Outbox/Celery、lease/fence、checkpoint、显式 Memory 复制、
模型授权/台账/UNKNOWN 停止边界；接入新 graph/schema/adapter 必须有对应授权、
版本与必要的 additive migration，不能绕过既有校验。

真正新增：诊断快照、输入证据类型、Requirement/Review/Assessment/Diagnostic/Action
Schema、交叉引用与覆盖校验、语义执行适配及独立质量评测。
F2-1 首个切片仅实现纯核心契约和测试，不宣称语义 Agent 或端到端产品已完成。

## 5. 本阶段不做与验收边界

不做视觉设计或前端实现、多岗位平台、自动投递、岗位抓取、简历上传解析、
自动来源发现、规划日历、行动追踪、自动 Memory 写入、匹配分数和 offer 预测。
不因本次开发授权自动进行付费模型调用或开放真实私人资料处理。

Contract Gate：JSON 往返、快照完整性、原文定位、Review 确认绑定、唯一 ID、
引用完整性、每要求评估覆盖、relation/support/finding 一致性、无行动数量下限。
Quality Gate：独立固定合成样例人工标注的要求强弱、抽取遗漏、匹配语义、
冲突处理及行动价值；结构校验通过不能冒充此 Gate 通过。

必测：0/1/2 条行动可 complete；缺口不导致 blocked；部分覆盖为 partial；
无可用评估为 blocked；学习不标实践；个人材料缺失不推导不会；
引用篡改/跨快照/重复 ID/未确认或过期 Review 拒绝。
