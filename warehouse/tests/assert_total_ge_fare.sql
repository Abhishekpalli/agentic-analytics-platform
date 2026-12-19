-- Singular test: total charged should never be below the metered fare
select trip_id from {{ ref('fct_trips') }} where total_amount + 0.01 < fare_amount
