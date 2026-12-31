from __future__ import annotations

from collections.abc import MutableMapping

_DATABASE_TEST_NAMES = (
    ("CR_DB_TEST_ADMIN_URL", "db_test_admin_url"),
    ("CR_DB_TEST_APP_PASSWORD", "db_test_app_password"),
    ("CR_DB_TEST_EXPECTED_DATA_DIR", "db_test_expected_data_dir"),
    ("CR_DB_TEST_DROP_ON_FAILURE", "db_test_drop_on_failure"),
)
_REDIS_TEST_NAMES = (("CR_AUTH_TEST_REDIS_URL", "AUTH_TEST_REDIS_URL"),)


def expose_database_test_environment(environment: MutableMapping[str, str]) -> None:
    for public_name, test_name in (*_DATABASE_TEST_NAMES, *_REDIS_TEST_NAMES):
        if public_name in environment and test_name not in environment:
            environment[test_name] = environment[public_name]
