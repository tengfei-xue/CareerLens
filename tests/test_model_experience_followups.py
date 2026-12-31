from cr_core.research.preparation_batch_adapter import (
    LEGACY_ARTIFACT_HASHES,
    SYSTEM_PROMPT,
    _followup_fallback,
    _review_followup_actions,
    answer_batch_artifact_candidates,
    answer_batch_artifact_hashes,
    needs_detail_followup,
)


def test_followup_requires_an_answer_and_is_bounded():
    actions = ["练习说明职责", "经历追问：你如何确定重试阈值？", "经历追问：你如何回滚？"]
    assert _review_followup_actions(actions, False) == ["练习说明职责"]
    assert _review_followup_actions(actions, True) == actions[:2]


def test_followup_only_action_is_kept_with_a_regular_practice_step():
    reviewed = _review_followup_actions(["经历追问：你如何确定重试阈值？"], True)
    assert len(reviewed) == 2
    assert reviewed[0] == "复盘这项岗位要求，并准备一个可说明的实例。"
    assert reviewed[1] == "经历追问：你如何确定重试阈值？"


def test_followup_only_action_is_dropped_when_not_eligible():
    assert _review_followup_actions(["经历追问：你如何确定重试阈值？"], False) == [
        "复盘这项岗位要求，并准备一个可说明的实例。"
    ]


def test_missing_model_followup_falls_back_to_a_bounded_question():
    actions = ["练习说明职责"]
    reviewed = _review_followup_actions(
        actions,
        True,
        fallback=_followup_fallback("熟悉 PostgreSQL 的锁与事务隔离", "做过一些相关的工作。"),
    )
    assert reviewed[:1] == actions
    assert len(reviewed) == 2
    assert reviewed[1].startswith("经历追问：")
    assert reviewed[1].endswith("？")


def test_fallback_followup_is_not_added_when_not_eligible():
    assert _review_followup_actions(
        ["练习说明职责"],
        False,
        fallback=_followup_fallback("熟悉 PostgreSQL", "做过一些相关的工作。"),
    ) == ["练习说明职责"]


def test_detail_followup_only_for_answers_without_method_or_verification():
    assert needs_detail_followup("做过一些订单相关的工作。") is True
    assert (
        needs_detail_followup(
            "我在订单履约平台负责库存扣减与幂等接口设计，峰值约每秒 3000 单，"
            "通过压测报告和线上 P99 监控验证稳定性。"
        )
        is False
    )


def test_fallback_followup_asks_a_new_angle_when_detail_is_already_specific():
    detail = (
        "我在订单履约平台负责库存扣减与幂等接口设计，峰值约每秒 3000 单，"
        "通过压测报告和线上 P99 监控验证稳定性。"
    )
    prompt = _followup_fallback("有高并发交易系统经验者优先", detail)
    assert prompt.startswith("经历追问：")
    assert "边界情况" in prompt


def test_followup_prompt_is_reachable_without_contradicting_the_batch_rule():
    text = " ".join(SYSTEM_PROMPT.split())
    assert "Do not invent experience or request another round." in text
    assert "This single optional action is the exception to the earlier instruction" in text
    assert "must not ask for a separate answer batch" in text
    assert "must not be embedded in another action" in text
    assert "add exactly one separate action" in text


def test_existing_v5_authorization_retains_its_artifact_hashes():
    assert LEGACY_ARTIFACT_HASHES == (
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "8c2e57e65a20ab829b3c62613ac68f3194a68e1760b23a0755480ec7ce25316f"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "85a31ce57c1894f7028b784a7676e669dd6e9eae47921359e767cf4acab59c0b"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "5727ae12ff0f1e3ccfcadf1e6f8c7e360fdd1e7b76da5db00c48619c8fec6d84"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "eed15671d16fd5ad38ad7599d9faf8d10a4bc5ef55c0c2ee57fb88f21eaf1f04"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "726e9cdded542a47c55c1c37201e416fdd1f07cdc826521e795e9c9221ceb38d"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "2d8d71e172c9dcc7e6e1d63abc2b389cb24cfb42405fb74d9ed55d9c5aab6305"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "18d3ec8b3a9f7a97c79f821bfcdc659faaab64d526eaade134231cdea357a8b3"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "0e5e295488c932d25dfedc79732313a462684ff8e78c6f10ac005a30576d5fc8"
            ),
        },
        {
            "prompt_version": "45c6d4aa09585da2fd74e22e8c5760fcf5831c4b23d1efbfec1472b0a61e973f",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "9f81884269e9796ed3c7c3067abbe5e130f13ce9985e75d891b1aae6225b8573"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "a429c7d325e1db37921e49185087b0c5c2f063ca81dcae6a63348b7b63fb111b"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "638b985f20f89fc1645def9225b4a5178005d3d80a593bf5c2924440464f81eb"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "addef32f16ca8706157350f9cc83ac0c87265439dae817bbe7388dd9a7f99ea9"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "13b372737c3dd8988e6c2e4af7fbc76130128f4aabe839d95b28a8bc97a21d3a"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "1b150a7172d45ce1192a3247deaeed473ff9792dd1c57cc6352479a251376237"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "1e67efa325d47242f4485b52bddaea0556ec0f5f95d7cc5ecab6074fa7c3ac05"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "c7bc49055e73b423e112170ca4c4efff06b391d8f81dfdbb5a3f3e9e0edd7403"
            ),
        },
        {
            "prompt_version": "61f82f0c694b9a17f6ebf926415540f2c2ed97c6fb5548442ae129677f1a8c43",
            "schema_sha256": "2c4256e79bea8ec19ab7056f0bb58e4f49afd34fa1e6d6404b005ff912e615c1",
            "payload_builder_sha256": (
                "ff73a6061c2b8d2ace7ef9e5aec265503e64ae311f31e88653f23aa5caa1f318"
            ),
        },
    )
    assert answer_batch_artifact_hashes() not in LEGACY_ARTIFACT_HASHES


def test_confirmed_v5_plan_still_matches_before_the_claim_filter_landed():
    legacy = LEGACY_ARTIFACT_HASHES[-1]
    assert legacy in answer_batch_artifact_candidates()
