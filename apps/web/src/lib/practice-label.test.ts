import assert from "node:assert/strict";
import { test } from "node:test";
import {
  editableTitle,
  fallbackTitle,
  practiceDetail,
  practiceInstructions,
  practiceInstructionsBeyondAction,
  practiceLine,
} from "./practice-label.ts";

const legacyExperience = {
  title: "差距自查 · 有高并发交易系统经验者优先。",
  instructions:
    "你补充的经历：大促期间订单量激增导致消息积压，我通过监控发现消费延迟上升，把幂等去重改为 Redis SETNX 并按业务键分区消费，积压在 10 分钟内消化。围绕自己的职责、技术选择与实际结果整理回答；这段自述不等于能力已验证。\n" +
    "用 3 分钟梳理订单核心链路，说明每个环节的稳定性保障点。",
};

test("库里已存的旧文案去掉内部口吻，还原成用户能读的行动句", () => {
  assert.equal(
    practiceLine(legacyExperience),
    "围绕你补充的经历整理回答：大促期间订单量激增导致消息积压，我通过监控发现消费延迟上升，把幂等去重改为 Redis SETNX 并按业务键分区消费，积压在 10 分钟内消化，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。",
  );
});

test("自述里含句号时保留整段，不截断", () => {
  const item = {
    title: "差距自查 · 有高并发交易系统经验者优先。",
    instructions: "你补充的经历：我做过库存扣减。也做过对账。围绕自己的职责、技术选择与实际结果整理回答；这段自述不等于能力已验证。",
  };
  assert.equal(
    practiceLine(item),
    "围绕你补充的经历整理回答：我做过库存扣减。也做过对账，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。",
  );
});

test("新生成的文案原样显示，不再二次改写", () => {
  const item = {
    title: "差距自查 · 有高并发交易系统经验者优先。",
    instructions: "围绕你补充的经历整理回答：负责交易链路压测，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。",
  };
  assert.equal(practiceLine(item), item.instructions);
});

test("完成检查之后的细节仍被裁掉", () => {
  const item = {
    title: "面试练习 · 熟悉 Kafka 或 RocketMQ",
    instructions: "练习题：Kafka 的幂等消费方案如何设计？完成检查：包含业务键、去重存储、失败重试与验证方式四部分。",
  };
  assert.equal(practiceLine(item), "练习题：Kafka 的幂等消费方案如何设计？");
  assert.equal(editableTitle(item), "练习题：Kafka 的幂等消费方案如何设计？");
});

test("练习前缀仍被去掉", () => {
  const item = {
    title: "学习实践 · 熟悉 Kafka 或 RocketMQ",
    instructions: "练习：实现一个带幂等去重的消息消费端，覆盖重复消息与失败重试。检查方式：重复投递同一消息，确认业务只生效一次。",
  };
  assert.equal(practiceLine(item), "实现一个带幂等去重的消息消费端，覆盖重复消息与失败重试。");
});

test("展开后的明细逐行还原，不把内部提示留给用户", () => {
  assert.equal(
    practiceInstructions(legacyExperience.instructions),
    [
      "围绕你补充的经历整理回答：大促期间订单量激增导致消息积压，我通过监控发现消费延迟上升，把幂等去重改为 Redis SETNX 并按业务键分区消费，积压在 10 分钟内消化，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。",
      "用 3 分钟梳理订单核心链路，说明每个环节的稳定性保障点。",
    ].join("\n"),
  );
  assert.ok(!practiceInstructions(legacyExperience.instructions).includes("这段自述不等于能力已验证"));
});

test("没有可读行动时回落到标题正文", () => {
  assert.equal(
    practiceLine({ title: "面试练习 · 熟悉 Kafka 或 RocketMQ", instructions: "   \n" }),
    "熟悉 Kafka 或 RocketMQ",
  );
  assert.equal(fallbackTitle("面试练习 · 熟悉 Kafka 或 RocketMQ"), "熟悉 Kafka 或 RocketMQ");
});
test("编辑表单的说明框不再重复行动句本身", () => {
  const item = {
    title: "差距自查 · 熟悉 React。",
    instructions:
      "把自述里的 React 交付经历整理成 2 个可演示的功能闭环，重点标注你在前后端衔接处的角色。\n" +
      "针对 Python 部分单独列一份现状清单：写过哪些脚本或服务。\n" +
      "完成标准：能说清每个闭环的输入、输出与验证方式。",
  };
  const action = practiceLine(item);
  const beyond = practiceInstructionsBeyondAction(item);
  assert.equal(beyond.includes(action), false);
  assert.equal(beyond, "针对 Python 部分单独列一份现状清单：写过哪些脚本或服务。\n完成标准：能说清每个闭环的输入、输出与验证方式。");
});

test("只有行动句一行时，说明框为空而不是把同一句再抄一遍", () => {
  const item = { title: "差距自查 · 熟悉 React。", instructions: "整理一份 React 交付经历的清单。" };
  assert.equal(practiceInstructionsBeyondAction(item), "");
});

test("列表行下方的说明只留行动句之外的内容", () => {
  const item = {
    title: "面试练习 · 熟悉 PostgreSQL 与常见 SQL 优化手段。",
    instructions: "自问：讲一个你优化过的 SQL，优化前是什么问题、如何定位、优化后效果如何？完成检查：能描述定位过程与验证结果。",
  };
  assert.equal(
    practiceLine(item),
    "自问：讲一个你优化过的 SQL，优化前是什么问题、如何定位、优化后效果如何？",
  );
  assert.equal(practiceDetail(item), "完成检查：能描述定位过程与验证结果。");
});

test("只有行动句时说明为空，后续各行仍然保留", () => {
  const item = {
    title: "差距自查 · 熟悉 React。",
    instructions: "整理一份 React 交付经历的清单。\n针对 Python 部分单独列一份现状清单。",
  };
  assert.equal(practiceDetail(item), "针对 Python 部分单独列一份现状清单。");
  assert.equal(practiceDetail({ title: "差距自查 · 熟悉 React。", instructions: "整理一份 React 交付经历的清单。" }), "");
});
