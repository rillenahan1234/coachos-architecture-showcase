CREATE TABLE public.profiles (
    id uuid PRIMARY KEY REFERENCES auth.users (id),
    account_role text NOT NULL CHECK (account_role IN ('coach', 'client')),
    coach_id uuid,
    assigned_coach_role text GENERATED ALWAYS AS ('coach'::text) STORED,
    CONSTRAINT profiles_id_role_unique UNIQUE (id, account_role),
    CONSTRAINT profiles_coach_fk FOREIGN KEY (coach_id, assigned_coach_role)
        REFERENCES public.profiles (id, account_role),
    CONSTRAINT profiles_coach_assignment_check CHECK (
        (account_role = 'coach' AND coach_id IS NULL)
        OR (account_role = 'client' AND coach_id IS NOT NULL AND coach_id <> id)
    )
);

CREATE INDEX profiles_coach_idx ON public.profiles (coach_id);

CREATE TABLE public.client_programs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.profiles (id),
    title text NOT NULL CHECK (char_length(btrim(title)) BETWEEN 1 AND 120),
    status text NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'active', 'ended')),
    starts_on date NOT NULL,
    ends_on date,
    CONSTRAINT client_programs_date_order_check CHECK (ends_on IS NULL OR ends_on >= starts_on),
    CONSTRAINT client_programs_client_id_unique UNIQUE (client_id, id)
);

CREATE TABLE public.weekly_checkins (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL,
    program_id uuid NOT NULL,
    week_start date NOT NULL CHECK (extract(isodow FROM week_start) = 1),
    completion_percent smallint NOT NULL CHECK (completion_percent BETWEEN 0 AND 100),
    CONSTRAINT weekly_checkins_program_owner_fk FOREIGN KEY (client_id, program_id)
        REFERENCES public.client_programs (client_id, id),
    CONSTRAINT weekly_checkins_program_week_unique UNIQUE (program_id, week_start)
);

CREATE INDEX weekly_checkins_client_program_idx ON public.weekly_checkins (client_id, program_id);

CREATE TABLE public.billing_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id uuid NOT NULL REFERENCES public.profiles (id),
    stripe_event_id text NOT NULL CHECK (stripe_event_id ~ '^evt_[A-Za-z0-9]+$'),
    event_type text NOT NULL CHECK (char_length(btrim(event_type)) > 0),
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT billing_events_stripe_event_id_unique UNIQUE (stripe_event_id)
);

CREATE INDEX billing_events_client_idx ON public.billing_events (client_id);
