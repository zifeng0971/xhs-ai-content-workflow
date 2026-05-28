create table if not exists quiz_products (
  id uuid primary key default gen_random_uuid(),
  hotspot_id uuid references hotspots(id) on delete set null,
  title text not null,
  subtitle text,
  product_title text,
  product_description text,
  slug text not null unique,
  status text default 'draft',
  dimensions_json jsonb not null default '[]'::jsonb,
  result_profiles_json jsonb not null default '[]'::jsonb,
  xhs_promotion_package_json jsonb not null default '{}'::jsonb,
  generation_metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

alter table quiz_products
  add column if not exists generation_metadata jsonb not null default '{}'::jsonb;

alter table quiz_products
  add column if not exists xhs_promotion_package_json jsonb not null default '{}'::jsonb;

create table if not exists quiz_questions (
  id uuid primary key default gen_random_uuid(),
  quiz_product_id uuid references quiz_products(id) on delete cascade,
  question_order integer not null,
  question_text text not null,
  options_json jsonb not null default '[]'::jsonb,
  created_at timestamptz default now()
);

create table if not exists quiz_access_codes (
  id uuid primary key default gen_random_uuid(),
  quiz_product_id uuid references quiz_products(id) on delete cascade,
  access_code text not null,
  max_uses integer default 9999,
  used_count integer default 0,
  is_active boolean default true,
  created_at timestamptz default now()
);

create table if not exists quiz_sessions (
  id uuid primary key default gen_random_uuid(),
  quiz_product_id uuid references quiz_products(id) on delete cascade,
  access_code text,
  answers_json jsonb not null default '[]'::jsonb,
  dimension_scores_json jsonb not null default '{}'::jsonb,
  result_profile_key text,
  result_payload_json jsonb not null default '{}'::jsonb,
  created_at timestamptz default now()
);

create index if not exists idx_quiz_products_hotspot_id on quiz_products(hotspot_id);
create index if not exists idx_quiz_products_slug on quiz_products(slug);
create index if not exists idx_quiz_questions_product_order on quiz_questions(quiz_product_id, question_order);
create index if not exists idx_quiz_access_codes_product_code on quiz_access_codes(quiz_product_id, access_code);
create index if not exists idx_quiz_sessions_product on quiz_sessions(quiz_product_id);
