CREATE SCHEMA coachos_private;
REVOKE ALL ON SCHEMA coachos_private FROM PUBLIC;
GRANT USAGE ON SCHEMA coachos_private TO authenticated;

-- Read the assignment as the migration owner to avoid recursive policies on profiles.
CREATE FUNCTION coachos_private.coaches_client(target_client_id uuid)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $function$
    SELECT EXISTS (
        SELECT 1
        FROM public.profiles AS client
        WHERE client.id = target_client_id
            AND client.account_role = 'client'
            AND client.coach_id = (SELECT auth.uid())
    );
$function$;

REVOKE ALL ON FUNCTION coachos_private.coaches_client(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION coachos_private.coaches_client(uuid) TO authenticated;

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.client_programs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.weekly_checkins ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.billing_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.profiles, public.client_programs, public.weekly_checkins, public.billing_events
    FROM PUBLIC, anon, authenticated, service_role;

GRANT SELECT ON TABLE public.profiles, public.client_programs, public.weekly_checkins, public.billing_events
    TO authenticated;
GRANT INSERT (client_id, title, status, starts_on, ends_on),
    UPDATE (title, status, starts_on, ends_on), DELETE
    ON TABLE public.client_programs TO authenticated;
GRANT INSERT (client_id, program_id, week_start, completion_percent),
    UPDATE (completion_percent), DELETE
    ON TABLE public.weekly_checkins TO authenticated;
GRANT SELECT, INSERT ON TABLE public.billing_events TO service_role;

CREATE POLICY profiles_read ON public.profiles
    FOR SELECT TO authenticated
    USING (id = (SELECT auth.uid()) OR coachos_private.coaches_client(id));

CREATE POLICY programs_read ON public.client_programs
    FOR SELECT TO authenticated
    USING (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id));

CREATE POLICY programs_insert ON public.client_programs
    FOR INSERT TO authenticated
    WITH CHECK (coachos_private.coaches_client(client_id));

CREATE POLICY programs_update ON public.client_programs
    FOR UPDATE TO authenticated
    USING (coachos_private.coaches_client(client_id))
    WITH CHECK (coachos_private.coaches_client(client_id));

CREATE POLICY programs_delete ON public.client_programs
    FOR DELETE TO authenticated
    USING (coachos_private.coaches_client(client_id));

CREATE POLICY checkins_read ON public.weekly_checkins
    FOR SELECT TO authenticated
    USING (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id));

CREATE POLICY checkins_insert ON public.weekly_checkins
    FOR INSERT TO authenticated
    WITH CHECK (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id));

CREATE POLICY checkins_update ON public.weekly_checkins
    FOR UPDATE TO authenticated
    USING (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id))
    WITH CHECK (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id));

CREATE POLICY checkins_delete ON public.weekly_checkins
    FOR DELETE TO authenticated
    USING (coachos_private.coaches_client(client_id));

CREATE POLICY billing_read ON public.billing_events
    FOR SELECT TO authenticated
    USING (client_id = (SELECT auth.uid()) OR coachos_private.coaches_client(client_id));
