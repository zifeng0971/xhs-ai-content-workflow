ALTER TABLE hotspots ADD COLUMN IF NOT EXISTS final_hotspot_score numeric default 0;
ALTER TABLE hotspots ADD COLUMN IF NOT EXISTS score_breakdown jsonb;
ALTER TABLE hotspots ADD COLUMN IF NOT EXISTS score_reasons jsonb;
ALTER TABLE hotspots ADD COLUMN IF NOT EXISTS source_count integer default 1;
ALTER TABLE hotspots ADD COLUMN IF NOT EXISTS source_detail jsonb;
