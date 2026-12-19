select
    location_id as zone_id,
    zone        as zone_name,
    borough,
    service_zone,
    service_zone = 'Airports' or location_id = 1 as is_airport
from {{ ref('stg_zones') }}
