create extension if not exists pgcrypto;

create table if not exists hotspots (
  id uuid primary key default gen_random_uuid(),
  keyword text not null,
  source text,
  raw_title text,
  raw_text text,
  heat_score numeric default 0,
  emotion_tag text,
  category text,
  status text default 'new',
  created_at timestamptz default now()
);

create table if not exists topics (
  id uuid primary key default gen_random_uuid(),
  hotspot_id uuid references hotspots(id) on delete set null,
  topic_name text not null,
  target_user text,
  test_type text,
  topic_score numeric default 0,
  conversion_potential numeric default 0,
  status text default 'ready_to_generate',
  created_at timestamptz default now()
);

create table if not exists content_packages (
  id uuid primary key default gen_random_uuid(),
  topic_id uuid references topics(id) on delete cascade,
  title text,
  titles jsonb,
  cover_text jsonb,
  caption text,
  questions jsonb,
  results jsonb,
  free_result text,
  paid_result text,
  hashtags jsonb,
  cta text,
  compliance_note text,
  quality_score numeric default 0,
  compliance_score numeric default 0,
  status text default 'draft',
  created_at timestamptz default now()
);

create table if not exists assets (
  id uuid primary key default gen_random_uuid(),
  content_package_id uuid references content_packages(id) on delete cascade,
  asset_type text not null,
  provider text,
  prompt text,
  local_path text,
  remote_url text,
  status text default 'created',
  created_at timestamptz default now()
);

create table if not exists posts (
  id uuid primary key default gen_random_uuid(),
  content_package_id uuid references content_packages(id) on delete set null,
  asset_id uuid references assets(id) on delete set null,
  platform text default 'xhs',
  manual_publish_url text,
  status text default 'manual_pending',
  published_at timestamptz,
  created_at timestamptz default now()
);

create table if not exists metrics (
  id uuid primary key default gen_random_uuid(),
  content_package_id uuid references content_packages(id) on delete set null,
  post_id uuid references posts(id) on delete set null,
  views integer default 0,
  likes integer default 0,
  collects integer default 0,
  comments integer default 0,
  shares integer default 0,
  conversions integer default 0,
  content_score numeric default 0,
  source text default 'manual',
  created_at timestamptz default now()
);

create table if not exists strategy_memory (
  id uuid primary key default gen_random_uuid(),
  strategy_type text not null,
  content text not null,
  score numeric default 0,
  evidence jsonb,
  created_at timestamptz default now()
);

create table if not exists prompt_versions (
  id uuid primary key default gen_random_uuid(),
  prompt_name text not null,
  version text not null,
  content text not null,
  notes text,
  created_at timestamptz default now()
);

create index if not exists idx_hotspots_status on hotspots(status);
create index if not exists idx_topics_status on topics(status);
create index if not exists idx_content_packages_status on content_packages(status);
create index if not exists idx_assets_content_package_id on assets(content_package_id);
create index if not exists idx_metrics_content_package_id on metrics(content_package_id);
