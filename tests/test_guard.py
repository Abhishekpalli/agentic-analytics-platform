import pytest

from agent.guard import GuardError, execute_readonly, validate_sql


def check(sql, schema):
    return validate_sql(sql, schema.allowed_tables, schema.sqlglot_schema(), max_rows=50)


def test_simple_select_passes_and_gets_limit(schema):
    v = check("select count(*) from fct_trips", schema)
    assert v.limited and "LIMIT 50" in v.sql
    assert v.tables == {"fct_trips"}


def test_existing_limit_kept(schema):
    v = check("select trip_id from fct_trips limit 3", schema)
    assert not v.limited and "LIMIT 3" in v.sql


def test_cte_and_join_pass(schema):
    check("""with t as (select pickup_zone_id, count(*) n from fct_trips group by 1)
             select z.borough, sum(n) from t join dim_zone z on t.pickup_zone_id = z.zone_id group by 1""", schema)


@pytest.mark.parametrize("sql", [
    "delete from fct_trips",
    "drop table fct_trips",
    "update fct_trips set fare_amount = 0",
    "insert into fct_trips select * from fct_trips",
    "create table x as select 1",
    "attach 'other.db'",
    "copy fct_trips to 'out.csv'",
    "pragma database_list",
    "install httpfs",
    "set threads = 1",
])
def test_write_and_admin_statements_rejected(sql, schema):
    with pytest.raises(GuardError):
        check(sql, schema)


def test_multiple_statements_rejected(schema):
    with pytest.raises(GuardError, match="one SQL statement"):
        check("select 1 from fct_trips; drop table fct_trips", schema)


@pytest.mark.parametrize("sql", [
    "select * from read_csv('/etc/passwd')",
    "select * from read_parquet('s3://bucket/x.parquet')",
    "select getenv('HOME') from fct_trips",
])
def test_file_and_env_functions_rejected(sql, schema):
    with pytest.raises(GuardError):
        check(sql, schema)


def test_unknown_table_rejected_with_helpful_message(schema):
    with pytest.raises(GuardError, match="Available tables"):
        check("select * from trips", schema)


def test_other_schema_rejected(schema):
    with pytest.raises(GuardError):
        check("select * from information_schema.tables", schema)


def test_hallucinated_column_rejected(schema):
    with pytest.raises(GuardError, match="column"):
        check("select tip_percentage from fct_trips", schema)


def test_syntax_error_reported(schema):
    with pytest.raises(GuardError, match="syntax"):
        check("select from where", schema)


def test_execute_is_read_only(warehouse):
    with pytest.raises(Exception):
        execute_readonly("delete from fct_trips", warehouse)


def test_execute_caps_rows(warehouse):
    r = execute_readonly("select * from fct_trips", warehouse, max_rows=2)
    assert len(r.rows) == 2 and r.truncated
