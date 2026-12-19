select location_id, borough, zone, service_zone
from read_parquet('{{ var("staging_path") }}/zones/*.parquet')
