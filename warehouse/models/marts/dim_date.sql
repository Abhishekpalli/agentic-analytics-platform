with bounds as (
    select min(pickup_at)::date as d0, max(pickup_at)::date as d1 from {{ ref('stg_trips') }}
),
days as (
    select unnest(generate_series(d0, d1, interval 1 day))::date as date_day from bounds
)
select
    cast(strftime(date_day, '%Y%m%d') as integer) as date_id,
    date_day                                      as full_date,
    year(date_day)                                as year,
    quarter(date_day)                             as quarter,
    month(date_day)                               as month,
    strftime(date_day, '%B')                      as month_name,
    day(date_day)                                 as day_of_month,
    isodow(date_day)                              as day_of_week,      -- 1 = Monday
    strftime(date_day, '%A')                      as day_name,
    isodow(date_day) in (6, 7)                    as is_weekend
from days
