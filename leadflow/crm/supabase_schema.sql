-- Same data model as leadflow/crm/store.py, for Postgres / Supabase.
-- Apply with the Supabase SQL editor or `psql -f supabase_schema.sql`.
-- Row Level Security: enable it and expose only via service-role keys from the backend.

create table if not exists leads (
    id text primary key,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    source text not null,
    channels jsonb not null default '[]',
    last_channel text,
    name text, email text, phone text, instagram_handle text,
    company text, location text,
    form_fields jsonb not null default '{}',
    need text, service_category text, budget_inr numeric, budget_is_monthly boolean,
    timeline_days int, decision_maker text, intent text,
    extracted jsonb,
    score text check (score in ('Hot', 'Warm', 'Cold')),
    score_points int, reason text, confidence numeric, signals jsonb,
    status text not null check (status in ('new','qualifying','awaiting_reply','scored','follow_up_sent',
                                            'meeting_booked','nurture','handed_over','closed','opted_out')),
    owner text not null default 'ai-agent',
    priority text not null default 'normal',
    last_route text,
    flags jsonb not null default '[]',
    clarification_asked boolean not null default false,
    clarification_asked_at timestamptz,
    no_reply_scored boolean not null default false,
    messages_sent int not null default 0,
    pending_slots jsonb,
    model text, prompt_version text, rubric_version text,
    opted_out_at timestamptz
);

create table if not exists identities (
    kind text not null check (kind in ('email', 'phone', 'instagram')),
    value text not null,
    lead_id text not null references leads(id),
    primary key (kind, value)
);

create table if not exists events (
    event_key text primary key,
    lead_id text references leads(id),
    status text not null,
    payload_hash text,
    received_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists inbound (
    id bigserial primary key, lead_id text not null references leads(id), event_key text not null unique,
    channel text not null, text text not null, received_at timestamptz not null
);

create table if not exists activities (
    id bigserial primary key, lead_id text not null references leads(id), at timestamptz not null default now(),
    type text not null, detail jsonb not null default '{}'
);

create table if not exists outbox (
    id text primary key, lead_id text not null references leads(id), idempotency_key text not null unique,
    channel text not null, template_id text not null, body text not null,
    status text not null check (status in ('queued', 'sent', 'failed')),
    attempts int not null default 0, last_error text,
    created_at timestamptz not null default now(), sent_at timestamptz
);

create table if not exists meetings (
    id text primary key, lead_id text not null references leads(id), slot text not null, platform text not null,
    status text not null, created_at timestamptz not null default now()
);

create table if not exists handovers (
    id bigserial primary key, lead_id text not null references leads(id), created_at timestamptz not null default now(),
    reason text not null, priority text not null, owner text not null, summary text not null,
    status text not null default 'open'
);

create table if not exists audit_log (
    id bigserial primary key, at timestamptz not null default now(), lead_id text, event_key text,
    step text not null, input jsonb, output jsonb, decision jsonb, action jsonb,
    model text, prompt_version text, latency_ms numeric
);

create table if not exists error_queue (
    id bigserial primary key, at timestamptz not null default now(), kind text not null,
    lead_id text, event_key text, error text not null, payload jsonb,
    attempts int not null default 0, resolved boolean not null default false
);

create index if not exists idx_leads_status on leads(status);
create index if not exists idx_activities_lead on activities(lead_id);
create index if not exists idx_audit_lead on audit_log(lead_id);
