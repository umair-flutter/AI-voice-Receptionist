-- AI Voice Receptionist schema for Supabase (Postgres).
-- The backend also auto-creates these tables on startup (SQLAlchemy create_all); run this file in the
-- Supabase SQL editor if you prefer to manage the schema yourself.

create table if not exists businesses (
  id                    varchar(64) primary key,
  name                  varchar(200) not null,
  industry              varchar(40)  default 'dental',
  country               varchar(2)   default 'US',
  timezone              varchar(64)  default 'America/New_York',
  phone_number          varchar(20) unique,
  vapi_phone_number_id  varchar(64) unique,
  sms_from              varchar(20),
  owner_name            varchar(120),
  owner_email           varchar(200),
  owner_phone           varchar(20),
  transfer_number       varchar(20),
  emergency_number      varchar(20),
  owner_sms_summaries   boolean default false,
  address               varchar(300),
  website               varchar(200),
  greeting              text,
  services              json default '[]',
  faqs                  json default '[]',
  custom_instructions   text,
  business_hours        json,
  holidays              json default '[]',
  slot_duration_min     integer default 30,
  slot_interval_min     integer default 30,
  buffer_min            integer default 0,
  min_notice_min        integer default 60,
  max_days_ahead        integer default 60,
  calendar_provider     varchar(20) default 'local',
  google_calendar_id    varchar(200) default 'primary',
  google_refresh_token  text,
  calcom_api_key        text,
  calcom_event_type_id  integer,
  mode                  varchar(20) default 'always',
  languages             json default '["en"]',
  voice_id              varchar(100),
  record_calls          boolean default true,
  personalize_returning_callers boolean default true,
  reminders_enabled     boolean default true,
  reminder_hours_before integer default 24,
  reminder_call_enabled boolean default false,
  crm_webhook_url       varchar(500),
  hubspot_token         text,
  avg_appointment_value double precision default 150,
  active                boolean default true,
  created_at            timestamptz default now()
);

create table if not exists customers (
  id           varchar(32) primary key,
  business_id  varchar(64) references businesses(id) on delete cascade,
  phone        varchar(20) not null,
  name         varchar(120),
  email        varchar(200),
  notes        text,
  sms_opt_out  boolean default false,
  call_count   integer default 0,
  first_seen   timestamptz default now(),
  last_seen    timestamptz default now(),
  constraint uq_customer_phone unique (business_id, phone)
);
create index if not exists ix_customers_business_id on customers(business_id);

create table if not exists appointments (
  id                 varchar(32) primary key,
  business_id        varchar(64) references businesses(id) on delete cascade,
  customer_id        varchar(32) references customers(id) on delete set null,
  name               varchar(120) not null,
  phone              varchar(20) not null,
  email              varchar(200),
  reason             text,
  service            varchar(120),
  start_time         timestamptz not null,
  end_time           timestamptz not null,
  status             varchar(20) default 'booked',
  confirmed          boolean default false,
  calendar_event_id  varchar(200),
  source             varchar(20) default 'voice',
  call_id            varchar(64),
  reminder_sent_at   timestamptz,
  cancelled_reason   text,
  created_at         timestamptz default now(),
  updated_at         timestamptz default now()
);
-- Double-booking guard: only one ACTIVE booking per start time per business.
create unique index if not exists uq_appointment_active_slot
  on appointments(business_id, start_time) where status = 'booked';
create index if not exists ix_appointments_business_start on appointments(business_id, start_time);
create index if not exists ix_appointments_phone on appointments(phone);
create index if not exists ix_appointments_call_id on appointments(call_id);

create table if not exists calls (
  id                 varchar(64) primary key,
  business_id        varchar(64) references businesses(id) on delete cascade,
  direction          varchar(10) default 'inbound',
  customer_phone     varchar(20),
  customer_name      varchar(120),
  started_at         timestamptz,
  ended_at           timestamptz,
  duration_seconds   double precision,
  ended_reason       varchar(100),
  status             varchar(20) default 'in-progress',
  outcome            varchar(30),
  tags               json default '[]',
  after_hours        boolean default false,
  summary            text,
  transcript         text,
  messages           json,
  recording_url      text,
  cost               double precision,
  structured_data    json,
  success_evaluation varchar(50),
  sentiment          varchar(20),
  owner_notified_at  timestamptz,
  created_at         timestamptz default now()
);
create index if not exists ix_calls_business_id on calls(business_id);
create index if not exists ix_calls_created_at on calls(created_at);
create index if not exists ix_calls_customer_phone on calls(customer_phone);

create table if not exists messages (
  id           varchar(32) primary key,
  business_id  varchar(64) references businesses(id) on delete cascade,
  call_id      varchar(64),
  name         varchar(120) not null,
  phone        varchar(20) not null,
  message      text not null,
  urgent       boolean default false,
  status       varchar(20) default 'new',
  channel      varchar(10) default 'voice',
  created_at   timestamptz default now()
);
create index if not exists ix_messages_business_id on messages(business_id);
create index if not exists ix_messages_created_at on messages(created_at);

create table if not exists tool_invocations (
  tool_call_id varchar(100) primary key,
  call_id      varchar(64),
  name         varchar(60) not null,
  arguments    json,
  result       text not null,
  created_at   timestamptz default now()
);
create index if not exists ix_tool_invocations_call_id on tool_invocations(call_id);

-- The backend connects with the service connection string, so lock the tables away from the
-- public anon/authenticated API roles (Supabase exposes tables via PostgREST by default).
alter table businesses       enable row level security;
alter table customers        enable row level security;
alter table appointments     enable row level security;
alter table calls            enable row level security;
alter table messages         enable row level security;
alter table tool_invocations enable row level security;
