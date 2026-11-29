-- docs/review/tenant_isolation_prototype/0022_bound_org_context.PROPOSED.sql
-- ─────────────────────────────────────────────────────────────────────────
-- PROPOSED, NOT A MIGRATION. It lives outside clinical/migrations/ on purpose: it is not part of any release, has never been applied
-- anywhere but disposable scratch databases by clinical/tests/test_stab_data11_isolation_review.py, and must not be executed on a
-- hospital database. It is the prototype of the stronger isolation designed in docs/review/DATA11_ISOLATION_REVIEW.md.
--
-- WHAT IT FIXES relative to migration 0021. 0021 binds the application role to an organisation through the transaction-local setting
-- `clinical.org_id`, which the application role can set to anything (or clear). Here the binding is a row that only a SECURITY
-- DEFINER function can write, keyed by (backend pid, transaction id), and the policies read THAT, never the setting:
--   * forging or clearing `clinical.org_id` has no effect;
--   * the organisation comes from a LIVE session row in the database (not from an argument), and one transaction binds one organisation;
--   * unbound = DENY (no rows), instead of 0021's permissive unbound state.
--
-- WHAT IT DOES NOT FIX (pinned by tests so nobody mistakes it for isolation against a compromised application):
--   * the application role may INSERT into `sessions`, so a compromised application can mint a live session for any user it can learn
--     the id of (other tables list user ids), then bind that organisation;
--   * `sessions` itself is readable, so live session ids of other tenants can be read and bound;
--   * every other org-scoped table (about fifty) has no row-level security at all.
-- Closing those needs the database to authenticate the tenant itself (session creation and credential checks moved behind SECURITY
-- DEFINER functions, session identifiers stored only as hashes) and RLS on every org-scoped table: an application refactor, not a patch.

CREATE TABLE public.org_context_binding (
    backend_pid INTEGER     NOT NULL,
    xact_id     TEXT        NOT NULL,
    org_id      UUID        NOT NULL,
    session_id  UUID        NOT NULL,
    bound_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (backend_pid, xact_id)
);
REVOKE ALL ON public.org_context_binding FROM PUBLIC;
REVOKE ALL ON public.org_context_binding FROM clinical_app, clinical_retention;

CREATE FUNCTION public.bind_org_context(p_session_id UUID) RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_org  UUID;
    v_xid  TEXT := pg_catalog.pg_current_xact_id()::text;
    v_prev UUID;
BEGIN
    SELECT s.org_id INTO v_org
      FROM public.sessions s
     WHERE s.session_id = p_session_id
       AND s.terminated_at IS NULL
       AND s.expires_at > pg_catalog.now()
       AND s.last_activity_at + pg_catalog.make_interval(mins => s.idle_timeout_minutes) > pg_catalog.now();
    IF v_org IS NULL THEN
        RAISE EXCEPTION 'bind_org_context: no live session' USING ERRCODE = '28000';
    END IF;
    SELECT b.org_id INTO v_prev FROM public.org_context_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = v_xid;
    IF v_prev IS NOT NULL AND v_prev <> v_org THEN
        RAISE EXCEPTION 'bind_org_context: this transaction is already bound to another organisation' USING ERRCODE = '42501';
    END IF;
    IF v_prev IS NULL THEN
        INSERT INTO public.org_context_binding (backend_pid, xact_id, org_id, session_id)
        VALUES (pg_catalog.pg_backend_pid(), v_xid, v_org, p_session_id);
    END IF;
    RETURN v_org;
END;
$$;
REVOKE ALL ON FUNCTION public.bind_org_context(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.bind_org_context(UUID) TO clinical_app;

CREATE FUNCTION public.bound_org() RETURNS UUID
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT b.org_id FROM public.org_context_binding b
     WHERE b.backend_pid = pg_catalog.pg_backend_pid() AND b.xact_id = pg_catalog.pg_current_xact_id()::text
$$;
REVOKE ALL ON FUNCTION public.bound_org() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.bound_org() TO clinical_app;

-- the policies now read the binding, and an unbound transaction sees and writes nothing
DROP POLICY org_isolation ON users;
DROP POLICY org_isolation ON samples;
DROP POLICY org_isolation ON exceptions;
DROP POLICY org_isolation_read ON audit_log;
DROP POLICY org_isolation_insert ON audit_log;

CREATE POLICY org_bound ON users      FOR ALL TO clinical_app USING (org_id = public.bound_org()) WITH CHECK (org_id = public.bound_org());
CREATE POLICY org_bound ON samples    FOR ALL TO clinical_app USING (org_id = public.bound_org()) WITH CHECK (org_id = public.bound_org());
CREATE POLICY org_bound ON exceptions FOR ALL TO clinical_app USING (org_id = public.bound_org()) WITH CHECK (org_id = public.bound_org());
CREATE POLICY org_bound_read   ON audit_log FOR SELECT TO clinical_app USING (org_id = public.bound_org());
CREATE POLICY org_bound_insert ON audit_log FOR INSERT TO clinical_app WITH CHECK (org_id IS NULL OR org_id = public.bound_org());
