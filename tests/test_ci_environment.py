from ci_environment import expose_database_test_environment


def test_public_database_test_environment_names_reach_the_test_suite() -> None:
    environment = {
        "CR_DB_TEST_ADMIN_URL": "postgresql://admin@127.0.0.1:54341/postgres",
        "CR_DB_TEST_APP_PASSWORD": "synthetic-password",
        "CR_DB_TEST_EXPECTED_DATA_DIR": "D:/synthetic/data",
        "CR_DB_TEST_DROP_ON_FAILURE": "1",
        "CR_AUTH_TEST_REDIS_URL": "redis://127.0.0.1:6390/0",
    }

    expose_database_test_environment(environment)

    assert environment["db_test_admin_url"] == environment["CR_DB_TEST_ADMIN_URL"]
    assert environment["db_test_app_password"] == environment["CR_DB_TEST_APP_PASSWORD"]
    assert environment["db_test_expected_data_dir"] == environment["CR_DB_TEST_EXPECTED_DATA_DIR"]
    assert environment["db_test_drop_on_failure"] == environment["CR_DB_TEST_DROP_ON_FAILURE"]
    assert environment["AUTH_TEST_REDIS_URL"] == "redis://127.0.0.1:6390/0"


def test_explicit_lowercase_test_environment_values_take_precedence() -> None:
    environment = {
        "CR_DB_TEST_ADMIN_URL": "postgresql://public@127.0.0.1:1/postgres",
        "db_test_admin_url": "postgresql://explicit@127.0.0.1:2/postgres",
    }

    expose_database_test_environment(environment)

    assert environment["db_test_admin_url"] == "postgresql://explicit@127.0.0.1:2/postgres"
