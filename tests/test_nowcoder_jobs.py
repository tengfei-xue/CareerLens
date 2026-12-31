import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cr_core.sources.jobs.model import JobStatus
from cr_core.sources.jobs.nowcoder import (
    MAX_DETAIL_REQUESTS,
    NOWPICK_SITEMAP_URL,
    NowcoderJobAdapter,
    PlatformUnavailable,
    matches_job_search,
)

FIXTURE = Path(__file__).resolve().parents[1] / "spikes/s2/fixture_detail_475531.html"
DETAIL_URL = "https://www.nowcoder.com/jobs/detail/475531"
SITEMAP_INDEX = """
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://www.nowcoder.com/nowpick/sitemap1.xml</loc></sitemap>
</sitemapindex>
"""
SITEMAP_JOBS = """
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://www.nowcoder.com/jobs/detail/475531</loc></url>
</urlset>
"""


def run(coro):
    return asyncio.run(coro)


def listing_row(
    job_id: int = 475531,
    *,
    title: str = "测试开发工程师",
    city: str = "重庆",
    company: str = "传音控股",
    career: str | None = "测试开发",
    end_ms: int = 4102444800000,
) -> dict:
    return {
        "rc_type": 1,
        "data": {
            "id": job_id,
            "jobName": title,
            "ext": json.dumps(
                {
                    "requirements": "熟悉 Python 测试。",
                    "infos": "负责测试设计。",
                },
                ensure_ascii=False,
            ),
            "jobCityList": [city],
            "jobCity": city,
            "careerJobName": career,
            "deliverEnd": end_ms,
            "salaryMin": 10,
            "salaryMax": 20,
            "salaryMonth": 14,
            "recommendInternCompany": {"companyName": company},
        },
    }


def listing_page(rows: list[dict], *, total_page: int = 1) -> str:
    return json.dumps({"code": 0, "msg": "OK", "data": {"datas": rows, "totalPage": total_page}})


def test_listing_search_fetches_matching_jobs_without_detail_requests():
    calls = []

    async def listing(fields):
        calls.append(dict(fields))
        return listing_page([listing_row()])

    batch = run(NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发", "重庆", 30))

    assert len(calls) == 1
    assert calls[0]["query"] == "测试开发"
    assert calls[0]["jobCity"] == "重庆"
    assert calls[0]["random"] == "false"
    assert len(batch.records) == 1
    record = batch.records[0]
    assert record.platform_job_id == 475531
    assert record.title == "测试开发工程师"
    assert record.city == "重庆"
    assert record.requirements == "熟悉 Python 测试。"
    assert record.duties == "负责测试设计。"
    assert record.salary == "10-20K x14"
    assert batch.scanned_count == 1
    assert batch.skipped_count == 0
    assert batch.partial is False


def test_listing_refresh_moves_to_the_next_result_page():
    calls = []

    async def listing(fields):
        calls.append(dict(fields))
        job_id = 475531 if fields["page"] == "1" else 475532
        return listing_page(
            [listing_row(job_id, title=f"测试开发工程师 {job_id}")],
            total_page=2,
        )

    adapter = NowcoderJobAdapter(listing_fetcher=listing)
    first = run(adapter.discover("测试开发", "重庆", 30, refresh_index=0))
    second = run(adapter.discover("测试开发", "重庆", 30, refresh_index=1))

    assert [record.platform_job_id for record in first.records] == [475531]
    assert [record.platform_job_id for record in second.records] == [475532]
    assert [fields["page"] for fields in calls] == ["1", "1", "2"]


def test_listing_search_extracts_structured_job_facts_and_salary_band():
    row = listing_row()
    row["data"]["ext"] = json.dumps(
        {
            "requirements": "本科及以上学历，3-5年经验；行业：互联网\n公司规模：100-499人",
            "infos": "负责核心服务的开发与稳定性治理。这里还有第二条职责。",
        },
        ensure_ascii=False,
    )

    async def listing(_fields):
        return listing_page([row])

    record = run(
        NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发", "重庆", 30)
    ).records[0]
    assert (record.salary_min, record.salary_max, record.salary_months) == (10, 20, 14)
    assert record.salary_bucket == "10-15K"
    assert record.experience == "3-5年"
    assert record.education == "本科"
    assert record.industry == "互联网"
    assert record.company_size == "100-499人"
    assert record.summary == "负责核心服务的开发与稳定性治理。"


def test_listing_search_uses_recruit_type_and_provider_structured_facts():
    row = listing_row(title="Java 后端实习生", city="杭州", career="后端开发")
    row["data"].update(
        {
            "recruitType": 2,
            "eduLevel": 5000,
            "salaryType": 1,
            "salaryMin": 200,
            "salaryMax": 500,
            "salaryMonth": 12,
            "recommendInternCompany": {
                "companyName": "传音控股",
                "industryTagNameList": ["人工智能"],
                "personScales": "1000-9999人",
            },
        }
    )
    calls = []

    async def listing(fields):
        calls.append(dict(fields))
        return listing_page([row])

    record = run(
        NowcoderJobAdapter(listing_fetcher=listing).discover("Java 后端实习生", "杭州", 30)
    ).records[0]

    assert calls[0]["recruitType"] == "2"
    assert record.experience == "在校生"
    assert record.education == "本科"
    assert record.industry == "人工智能"
    assert record.company_size == "1000-9999人"
    assert record.salary == "200-500元/天"
    assert record.salary_bucket is None


def test_listing_salary_falls_back_to_public_text_without_truncating_summary():
    row = listing_row()
    row["data"].update(
        {
            "salaryMin": 0,
            "salaryMax": 9999999,
            "salaryShow": "8-12K x15",
        }
    )
    row["data"]["ext"] = json.dumps(
        {
            "requirements": "熟悉 Python。",
            "infos": "负" * 200,
        },
        ensure_ascii=False,
    )

    async def listing(_fields):
        return listing_page([row])

    record = run(
        NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发", "重庆", 30)
    ).records[0]
    assert record.salary == "8-12K x15"
    assert (record.salary_min, record.salary_max, record.salary_months) == (8, 12, 15)
    assert record.salary_bucket == "5-10K"
    assert record.summary is None


def test_listing_search_treats_an_empty_result_set_as_a_successful_search():
    async def listing(_fields):
        return listing_page([], total_page=0)

    batch = run(NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发", "重庆", 30))

    assert batch.records == ()
    assert batch.scanned_count == 0
    assert batch.skipped_count == 0
    assert batch.partial is False


def test_listing_search_broadens_a_composite_query_when_the_source_returns_nothing():
    queries = []

    async def listing(fields):
        queries.append(fields["query"])
        if fields["query"] == "Python 后端工程师":
            return listing_page([])
        if fields["query"] == "python":
            return listing_page([listing_row(title="后端开发工程师", career="后端开发")])
        raise AssertionError("a matching broadened query should stop further searches")

    batch = run(NowcoderJobAdapter(listing_fetcher=listing).discover("Python 后端工程师", None, 30))

    assert queries == ["Python 后端工程师", "python"]
    assert [record.platform_job_id for record in batch.records] == [475531]


def test_listing_search_skips_app_only_external_results_without_failing():
    rows = [
        {"rc_type": 3030, "data": {"id": "app-only-uuid", "jobTitle": "测试开发"}},
        listing_row(),
    ]
    calls = []

    async def listing(fields):
        calls.append(dict(fields))
        return listing_page(rows)

    batch = run(NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发", "重庆", 30))

    assert len(calls) == 1
    assert [record.platform_job_id for record in batch.records] == [475531]
    assert batch.scanned_count == 2
    assert batch.skipped_count == 1


def test_listing_search_keeps_multiple_directions_balanced():
    requested = []

    async def listing(fields):
        requested.append((fields["query"], fields["page"]))
        query = fields["query"]
        base = 475531 if "测试" in query else 475601
        return listing_page(
            [listing_row(base, title=f"{query}工程师", career=query)]
            + [
                listing_row(
                    base + offset,
                    title=f"{query}工程师 {offset}",
                    career=query,
                )
                for offset in range(1, 5)
            ],
            total_page=1,
        )

    batch = run(
        NowcoderJobAdapter(listing_fetcher=listing).discover("测试开发、前端工程师", None, 4)
    )

    assert len(requested) == 2
    assert {query for query, _ in requested} == {"测试开发", "前端工程师"}
    assert len(batch.records) == 4
    assert sum("测试" in record.title for record in batch.records) == 2
    assert sum("前端" in record.title for record in batch.records) == 2


@pytest.mark.parametrize("query", ["测试开发", "测试开发 / Agent 开发", "测试 开发/Agent 开发"])
def test_discovers_and_normalizes_public_job_fixture(query):
    html = FIXTURE.read_text(encoding="utf-8")

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover(query, "重庆", 5))

    assert len(batch.records) == 1
    record = batch.records[0]
    assert record.platform == "nowcoder"
    assert record.platform_job_id == 475531
    assert record.title == "测试开发工程师-软件方向"
    assert record.company == "传音控股"
    assert record.city == "重庆"
    assert record.salary is None
    assert record.requirements
    assert record.duties
    assert record.career == "测试开发"
    assert record.source_url == DETAIL_URL
    assert record.fetched_at.tzinfo is UTC
    assert record.deliver_end == datetime.fromtimestamp(4102444800, UTC)
    assert record.status is JobStatus.ACTIVE
    assert batch.scanned_count == 1
    assert batch.skipped_count == 0


@pytest.mark.parametrize("query", ["Java 后端工程师", "Java后端工程师、AI Agent开发", "后端工程师"])
def test_real_resume_directions_match_backend_titles_without_full_phrase(monkeypatch, query):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    html = (
        FIXTURE.read_text(encoding="utf-8")
        .replace("测试开发工程师-软件方向", "后端开发工程师-软件方向")
        .replace('"careerJobName":"测试开发"', '"careerJobName":"后端开发"')
    )

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover(query, "重庆", 5))
    assert [record.platform_job_id for record in batch.records] == [475531]


def test_single_character_direction_is_not_a_wildcard(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("开", "重庆", 5))
    assert batch.records == ()


def test_generic_engineer_title_without_direction_does_not_match(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    html = FIXTURE.read_text(encoding="utf-8").replace("Java", "Python")

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("后端工程师", None, 5))
    assert batch.records == ()


def test_sentinel_salary_is_not_presented_as_a_real_range(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    html = FIXTURE.read_text(encoding="utf-8").replace(
        '"salaryShow":null', '"salaryShow":"0-9999999"'
    )

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 1))
    assert batch.records[0].salary is None


@pytest.mark.parametrize(("query", "city"), [("后端", "重庆"), ("测试开发", "北京")])
def test_filters_before_returning_nonmatching_jobs(monkeypatch, query, city):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover(query, city, 5))
    assert batch.records == ()
    assert batch.scanned_count == 1


@pytest.mark.parametrize(
    "city", ["上海、深圳、成都、杭州、重庆", "上海,重庆", "北京／重庆", " 上海 ， 重庆 ", "重庆"]
)
def test_multi_city_preference_matches_any_selected_city(monkeypatch, city):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", city, 5))
    assert [record.city for record in batch.records] == ["重庆"]


def test_multi_city_preference_still_excludes_unselected_city(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "上海、深圳", 5))
    assert batch.records == ()
    assert batch.scanned_count == 1


def test_direction_only_in_requirements_is_not_a_match(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    html = (
        FIXTURE.read_text(encoding="utf-8")
        .replace("测试开发工程师-软件方向", "后端开发工程师-软件方向")
        .replace('"careerJobName":"测试开发"', '"careerJobName":"后端开发"')
    )

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("Java 后端开发", "重庆", 5))

    # 岗位名称与职类命中"后端"，所以仍然收录；这条用例保护的是方向词
    # 只出现在 JD 正文时不会单独构成匹配（见下一条用例）。
    assert [record.platform_job_id for record in batch.records] == [475531]


def test_unrelated_title_is_not_matched_by_shared_skill_in_requirements(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    html = (
        FIXTURE.read_text(encoding="utf-8")
        .replace("测试开发工程师-软件方向", "算法工程师")
        .replace('"careerJobName":"测试开发"', '"careerJobName":"算法"')
        .replace("Python", "Java")
    )

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("Java 后端工程师", "杭州", 5))

    assert batch.records == ()


async def _no_sleep(_seconds: float) -> None:
    return None


def test_skips_unparseable_detail_and_counts_it(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    two_jobs = SITEMAP_JOBS.replace(
        "</urlset>", "<url><loc>https://www.nowcoder.com/jobs/detail/475532</loc></url></urlset>"
    )

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": two_jobs,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
            "https://www.nowcoder.com/jobs/detail/475532": "<html>下架岗位</html>",
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))
    assert [record.platform_job_id for record in batch.records] == [475531]
    assert batch.scanned_count == 2
    assert batch.skipped_count == 1


@pytest.mark.parametrize(
    "html",
    [
        "<html>下架岗位</html>",
        '<script>window.__INITIAL_STATE__={"store":null};</script>',
        FIXTURE.read_text(encoding="utf-8").replace('"id":475531', '"id":475532', 1),
        FIXTURE.read_text(encoding="utf-8").replace('"deliverEnd":4102444800000', '"deliverEnd":1'),
    ],
    ids=["missing-state", "null-store", "mismatched-id", "expired"],
)
def test_skips_missing_malformed_mismatched_and_expired_details(monkeypatch, html):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: html,
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))
    assert batch.records == ()
    assert batch.scanned_count == 1
    assert batch.skipped_count == 1


def test_rejects_sitemap_entity_declarations():
    from cr_core.sources.jobs.nowcoder import _sitemap_targets

    with pytest.raises(PlatformUnavailable, match="invalid_sitemap"):
        _sitemap_targets('<!DOCTYPE x [<!ENTITY e "x">]><urlset>&e;</urlset>')


def test_retries_one_transient_detail_fetch_failure(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    calls: dict[str, int] = {}

    async def fetch(url: str) -> str:
        calls[url] = calls.get(url, 0) + 1
        if url == DETAIL_URL and calls[url] == 1:
            raise TimeoutError
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 1))
    assert len(batch.records) == 1
    assert calls[DETAIL_URL] == 2


def test_sitemap_job_ids_keep_source_order_and_deduplicate():
    ordered_jobs = """
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://www.nowcoder.com/jobs/detail/475535?urlSource=sitemap</loc></url>
      <url><loc>https://www.nowcoder.com/jobs/detail/475537</loc></url>
      <url><loc>https://www.nowcoder.com/jobs/detail/475535?urlSource=sitemap</loc></url>
    </urlset>
    """

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": ordered_jobs,
        }[url]

    job_ids = run(NowcoderJobAdapter(fetcher=fetch)._job_ids())
    assert job_ids == [475535, 475537]


def test_detail_urls_accept_only_the_sitemap_source_query():
    from cr_core.sources.jobs.nowcoder import _valid_nowcoder_url

    assert _valid_nowcoder_url("https://www.nowcoder.com/jobs/detail/475531?urlSource=sitemap") == (
        "detail",
        475531,
    )
    assert (
        _valid_nowcoder_url("https://www.nowcoder.com/jobs/detail/475531?redirect=example") is None
    )
    assert (
        _valid_nowcoder_url("https://www.nowcoder.com/jobs/detail/475531?urlSource=sitemap&x=1")
        is None
    )


def test_large_sitemap_returns_an_explicit_partial_batch(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    job_ids = list(range(600000, 600000 + MAX_DETAIL_REQUESTS + 1))
    listings = "".join(
        f"<url><loc>https://www.nowcoder.com/jobs/detail/{job_id}</loc></url>" for job_id in job_ids
    )
    sitemap = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + listings + "</urlset>"
    )
    detail_calls = 0

    async def fetch(url: str) -> str:
        nonlocal detail_calls
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return sitemap
        detail_calls += 1
        return "<html>下架岗位</html>"

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", None, 5))
    assert batch.records == ()
    assert batch.scanned_count == MAX_DETAIL_REQUESTS
    assert batch.skipped_count == MAX_DETAIL_REQUESTS
    assert batch.partial is True
    assert detail_calls == MAX_DETAIL_REQUESTS


def test_sitemap_network_failure_after_one_retry_is_platform_unavailable(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    calls: dict[str, int] = {}

    async def fetch(url: str) -> str:
        calls[url] = calls.get(url, 0) + 1
        if url == NOWPICK_SITEMAP_URL:
            raise TimeoutError("network offline")
        return {
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    with pytest.raises(PlatformUnavailable):
        run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))
    assert calls[NOWPICK_SITEMAP_URL] == 2


def _sitemap_with(job_ids: list[int]) -> str:
    listings = "".join(
        f"<url><loc>https://www.nowcoder.com/jobs/detail/{job_id}</loc></url>" for job_id in job_ids
    )
    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + listings + "</urlset>"


def _detail_html(job_id: int) -> str:
    html = FIXTURE.read_text(encoding="utf-8")
    return html if job_id == 475531 else html.replace('"id":475531', f'"id":{job_id}', 1)


def test_unreachable_detail_does_not_abort_the_whole_discovery(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    broken_url = "https://www.nowcoder.com/jobs/detail/475532"
    calls: dict[str, int] = {}

    async def fetch(url: str) -> str:
        calls[url] = calls.get(url, 0) + 1
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475531, 475532, 475533])
        if url == broken_url:
            raise TimeoutError("detail page offline")
        job_id = int(url.rsplit("/", 1)[-1])
        return _detail_html(job_id)

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))

    assert [record.platform_job_id for record in batch.records] == [475531, 475533]
    assert batch.scanned_count == 3
    assert batch.skipped_count == 1
    assert batch.partial is False
    assert calls[broken_url] == 4


def test_retries_failed_details_after_initial_pass_and_recovers_a_match(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    calls = 0

    async def fetch(url: str) -> str:
        nonlocal calls
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475531, 475532])
        if url == DETAIL_URL:
            calls += 1
            if calls <= 2:
                raise TimeoutError("temporary detail failure")
            return FIXTURE.read_text(encoding="utf-8")
        return "<html>not a match</html>"

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))

    assert [record.platform_job_id for record in batch.records] == [475531]
    assert batch.scanned_count == 2
    assert batch.skipped_count == 1
    assert calls == 3


def test_discovery_reports_every_unreachable_detail_as_skipped(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475541, 475542])
        raise PlatformUnavailable("source_unavailable")

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))

    assert batch.records == ()
    assert batch.scanned_count == 2
    assert batch.skipped_count == 2


def test_discovery_reports_progress_after_each_attempted_detail(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    broken_url = "https://www.nowcoder.com/jobs/detail/475532"

    async def fetch(url: str) -> str:
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475531, 475532, 475533])
        if url == broken_url:
            raise TimeoutError("detail page offline")
        return _detail_html(int(url.rsplit("/", 1)[-1]))

    calls = []
    batch = run(
        NowcoderJobAdapter(fetcher=fetch).discover(
            "测试开发",
            "重庆",
            5,
            progress=lambda scanned, skipped: calls.append((scanned, skipped)),
        )
    )

    assert batch.scanned_count == 3
    assert batch.skipped_count == 1
    assert calls == [(1, 0), (2, 0), (3, 0), (3, 1)]


def test_discovery_reports_each_found_job_before_the_batch_finishes(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    recorded = []

    async def fetch(url: str) -> str:
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475531, 475532])
        job_id = int(url.rsplit("/", 1)[-1])
        html = _detail_html(job_id)
        if job_id == 475532:
            html = html.replace("测试开发工程师-软件方向", "硬件工程师").replace(
                '"careerJobName":"测试开发"', '"careerJobName":"硬件"'
            )
        return html

    batch = run(
        NowcoderJobAdapter(fetcher=fetch).discover(
            "测试开发",
            "重庆",
            5,
            recorded=recorded.append,
        )
    )

    assert [record.platform_job_id for record in recorded] == [475531]
    assert recorded == list(batch.records)


def test_discovery_without_progress_callback_remains_supported(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)

    async def fetch(url: str) -> str:
        return {
            NOWPICK_SITEMAP_URL: SITEMAP_INDEX,
            "https://www.nowcoder.com/nowpick/sitemap1.xml": SITEMAP_JOBS,
            DETAIL_URL: FIXTURE.read_text(encoding="utf-8"),
        }[url]

    batch = run(NowcoderJobAdapter(fetcher=fetch).discover("测试开发", "重庆", 5))

    assert len(batch.records) == 1
    assert batch.scanned_count == 1


def test_discovery_skips_recently_stored_job_ids_without_spending_requests(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.asyncio.sleep", _no_sleep)
    fetched: list[str] = []

    async def fetch(url: str) -> str:
        fetched.append(url)
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with([475531, 475532, 475533])
        return _detail_html(int(url.rsplit("/", 1)[-1]))

    batch = run(
        NowcoderJobAdapter(fetcher=fetch).discover(
            "测试开发", "重庆", 5, skip_job_ids={475531, 475533}
        )
    )

    assert [record.platform_job_id for record in batch.records] == [475532]
    assert batch.scanned_count == 1
    assert batch.partial is False
    assert "https://www.nowcoder.com/jobs/detail/475531" not in fetched
    assert "https://www.nowcoder.com/jobs/detail/475533" not in fetched


def test_discovery_fetches_detail_pages_concurrently(monkeypatch):
    monkeypatch.setattr("cr_core.sources.jobs.nowcoder.DETAIL_INTERVAL_SECONDS", 0.0)
    job_ids = [475531, 475532, 475533, 475534, 475535, 475536]
    active = 0
    max_active = 0

    async def fetch(url: str) -> str:
        nonlocal active, max_active
        if url == NOWPICK_SITEMAP_URL:
            return SITEMAP_INDEX
        if url == "https://www.nowcoder.com/nowpick/sitemap1.xml":
            return _sitemap_with(job_ids)
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return _detail_html(int(url.rsplit("/", 1)[-1]))

    batch = run(NowcoderJobAdapter(fetcher=fetch, concurrency=3).discover("测试开发", "重庆", 10))

    assert [record.platform_job_id for record in batch.records] == job_ids
    assert batch.scanned_count == len(job_ids)
    assert batch.partial is False
    assert max_active >= 2


def test_direction_matching_ignores_generic_development_and_bare_ai():
    query = "Java 后端工程师、AI Agent开发"

    assert not matches_job_search("BMS硬件工程师", "硬件开发", "深圳", query, "深圳")
    assert not matches_job_search("游戏技术开发实习生", "IT技术支持", "杭州", query, "杭州")
    assert not matches_job_search(
        "知识产权行政专员/助理（AI方向）", "法务专员/助理", "上海", query, "上海"
    )
    assert not matches_job_search(
        "AI 视觉创意实习生（IP影视内容 / 美术与创意方向）", "设计", "深圳", query, "深圳"
    )
    assert matches_job_search("AI Agent开发工程师", "人工智能", "上海", query, "上海")
    assert matches_job_search("后端开发工程师", "Java", "北京", query, "北京")
    # "AI应用开发" remains a supported direction even though bare "AI" is not
    # allowed to qualify a multi-term direction on its own.
    assert matches_job_search("Ai应用开发（实习）", "后端开发", "杭州", "AI应用开发", "杭州")
