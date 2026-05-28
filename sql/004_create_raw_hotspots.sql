create table if not exists raw_hotspots (
  id uuid primary key default gen_random_uuid(),
  run_id text,
  provider text not null,
  source_platform text not null,
  source_id text,
  source_url text,
  source_keyword text,
  raw_title text,
  raw_text text,
  raw_author_name text,
  raw_like_count numeric,
  raw_comment_count numeric,
  raw_collect_count numeric,
  raw_share_count numeric,
  raw_publish_time text,
  raw_payload_json jsonb,
  dedupe_key text not null,
  collected_at timestamptz default now(),
  created_at timestamptz default now()
);

create unique index if not exists idx_raw_hotspots_dedupe_key on raw_hotspots(dedupe_key);
create index if not exists idx_raw_hotspots_provider_collected_at on raw_hotspots(provider, collected_at desc);
