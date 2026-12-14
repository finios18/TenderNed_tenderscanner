-- Apply after database/001_scanner.sql in the SAME database used by the website.
BEGIN;
CREATE TABLE scanner.admins (user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE);
CREATE TABLE scanner.settings (
  company_id text PRIMARY KEY CHECK (company_id ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
  definition jsonb NOT NULL,
  revision integer NOT NULL DEFAULT 1,
  requested_at timestamptz,
  handled_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid REFERENCES auth.users(id) ON DELETE SET NULL
);
CREATE TABLE scanner.settings_history (
  company_id text NOT NULL REFERENCES scanner.settings(company_id),
  revision integer NOT NULL, definition jsonb NOT NULL,
  changed_at timestamptz NOT NULL DEFAULT now(), changed_by uuid,
  PRIMARY KEY(company_id,revision)
);
CREATE TABLE scanner.scheduler_health (
  singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
  checked_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE scanner.admins ENABLE ROW LEVEL SECURITY;
ALTER TABLE scanner.settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE scanner.settings_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE scanner.scheduler_health ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON scanner.admins,scanner.settings,scanner.settings_history FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE ON scanner.settings TO scanner_worker;
CREATE POLICY worker ON scanner.settings TO scanner_worker USING(true) WITH CHECK(true);
GRANT SELECT,INSERT,UPDATE ON scanner.scheduler_health TO scanner_worker;
CREATE POLICY worker ON scanner.scheduler_health TO scanner_worker USING(true) WITH CHECK(true);

CREATE FUNCTION public.scanner_is_admin() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path='' AS $$
 SELECT EXISTS(SELECT 1 FROM scanner.admins a JOIN auth.users u ON u.id=a.user_id
   WHERE a.user_id=auth.uid() AND u.email_confirmed_at IS NOT NULL)
$$;

CREATE FUNCTION scanner.validate_definition(cid text, d jsonb) RETURNS void
LANGUAGE plpgsql SET search_path='' AS $$
DECLARE c jsonb; k text; v jsonb; item jsonb;
BEGIN
 IF cid IS NULL OR cid !~ '^[a-z0-9][a-z0-9_-]{0,63}$' OR jsonb_typeof(d) IS DISTINCT FROM 'object'
   THEN RAISE EXCEPTION 'Ongeldige bedrijfsconfiguratie'; END IF;
 IF (d - ARRAY['name','run_time','send_email','recipient','prompt','config']) <> '{}'::jsonb
   OR NOT d ?& ARRAY['name','run_time','send_email','recipient','prompt','config']
   OR jsonb_typeof(d->'name') IS DISTINCT FROM 'string' OR length(trim(d->>'name')) NOT BETWEEN 1 AND 250
   OR jsonb_typeof(d->'prompt') IS DISTINCT FROM 'string' OR length(trim(d->>'prompt')) NOT BETWEEN 1 AND 30000
   OR jsonb_typeof(d->'run_time') IS DISTINCT FROM 'string' OR d->>'run_time' !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
   OR jsonb_typeof(d->'send_email') IS DISTINCT FROM 'boolean'
   OR jsonb_typeof(d->'recipient') IS DISTINCT FROM 'string' OR length(d->>'recipient')>320
   OR ((d->>'recipient')<>'' AND d->>'recipient' !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$')
   OR ((d->>'send_email')::boolean AND d->>'recipient'='')
   THEN RAISE EXCEPTION 'Controleer naam, tijdstip, prompt en ontvangstadres'; END IF;
 c:=d->'config';
 IF jsonb_typeof(c) IS DISTINCT FROM 'object' OR (c-ARRAY['schema_version','id','api','filters','scan','prompt_file','schedule','retrieval'])<>'{}'::jsonb
   OR NOT c ?& ARRAY['schema_version','id','api','filters','scan','prompt_file','schedule','retrieval']
   OR c->'schema_version' IS DISTINCT FROM '1'::jsonb OR jsonb_typeof(c->'id') IS DISTINCT FROM 'string' OR c->>'id' IS DISTINCT FROM cid
   OR c->>'prompt_file' IS DISTINCT FROM '__managed__'
   THEN RAISE EXCEPTION 'Ongeldig scannerschema'; END IF;
 IF jsonb_typeof(c->'api') IS DISTINCT FROM 'object'
   OR NOT (c->'api') ?& ARRAY['publicatieType','typeOpdracht','nationaalOfEuropees']
   OR ((c->'api')-ARRAY['publicatieType','typeOpdracht','nationaalOfEuropees'])<>'{}'::jsonb
   THEN RAISE EXCEPTION 'Ongeldige API-filters'; END IF;
 FOR k,v IN SELECT * FROM jsonb_each(c->'api') LOOP
   IF jsonb_typeof(v) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'Ongeldige filtergroep'; END IF;
   IF (k='publicatieType' AND (v-ARRAY['MAC','VAK','AAO','VBE','REC','AGO','AAW'])<>'{}'::jsonb)
      OR (k='typeOpdracht' AND (v-ARRAY['D','L','W'])<>'{}'::jsonb)
      OR (k='nationaalOfEuropees' AND (v-ARRAY['NL','EU'])<>'{}'::jsonb)
      OR EXISTS(SELECT 1 FROM jsonb_each(v) e WHERE jsonb_typeof(e.value)<>'boolean')
      OR NOT EXISTS(SELECT 1 FROM jsonb_each(v) e WHERE e.value='true'::jsonb)
      THEN RAISE EXCEPTION 'Kies minstens één optie per API-filtergroep'; END IF;
 END LOOP;
 v:=c->'filters';
 IF jsonb_typeof(v) IS DISTINCT FROM 'object' OR (v-ARRAY['cpv_whitelist','keywords'])<>'{}'::jsonb
    OR jsonb_typeof(v->'cpv_whitelist') IS DISTINCT FROM 'array' OR jsonb_typeof(v->'keywords') IS DISTINCT FROM 'array'
    THEN RAISE EXCEPTION 'CPV en zoekwoorden ontbreken'; END IF;
 IF jsonb_array_length(v->'cpv_whitelist') NOT BETWEEN 1 AND 10000 OR jsonb_array_length(v->'keywords') NOT BETWEEN 1 AND 300
    THEN RAISE EXCEPTION 'Vul CPV-codes en zoekwoorden in'; END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(v->'cpv_whitelist') LOOP
   IF jsonb_typeof(item)<>'string' OR item#>>'{}' !~ '^[0-9]{8}(-[0-9])?$' THEN RAISE EXCEPTION 'Ongeldige CPV-code'; END IF;
 END LOOP;
 FOR item IN SELECT * FROM jsonb_array_elements(v->'keywords') LOOP
   IF jsonb_typeof(item)<>'string' OR length(trim(item#>>'{}')) NOT BETWEEN 1 AND 150 THEN RAISE EXCEPTION 'Ongeldig zoekwoord'; END IF;
 END LOOP;
 v:=c->'schedule';
 IF jsonb_typeof(v) IS DISTINCT FROM 'object' OR (v-ARRAY['enabled','interval_days','start_date'])<>'{}'::jsonb
   OR jsonb_typeof(v->'enabled') IS DISTINCT FROM 'boolean'
   OR v->'interval_days' IS NULL OR v->'interval_days' NOT IN ('1','2','3','7','14')
   OR jsonb_typeof(v->'start_date') IS DISTINCT FROM 'string' OR v->>'start_date' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
   THEN RAISE EXCEPTION 'Ongeldige planning'; END IF;
 PERFORM (v->>'start_date')::date;
 v:=c->'retrieval';
 IF jsonb_typeof(v) IS DISTINCT FROM 'object' OR (v-ARRAY['first_publication_date','overlap_days','through'])<>'{}'::jsonb
   OR v->>'through' IS DISTINCT FROM 'yesterday'
   OR jsonb_typeof(v->'overlap_days') IS DISTINCT FROM 'number' OR v->>'overlap_days' !~ '^[0-9]+$'
   OR (v->>'overlap_days')::integer NOT BETWEEN 0 AND 30
   OR jsonb_typeof(v->'first_publication_date') IS DISTINCT FROM 'string' OR v->>'first_publication_date' !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
   THEN RAISE EXCEPTION 'Ongeldige ophaalperiode'; END IF;
 PERFORM (v->>'first_publication_date')::date;
 v:=c->'scan';
 IF jsonb_typeof(v) IS DISTINCT FROM 'object' OR (v-ARRAY['days','pages','throttle','zip_max_mb','zip_follow_nested','analyze_openai','openai_model'])<>'{}'::jsonb
   OR NOT v ?& ARRAY['days','pages','throttle','zip_max_mb','zip_follow_nested','analyze_openai']
   OR jsonb_typeof(v->'analyze_openai') IS DISTINCT FROM 'boolean' OR jsonb_typeof(v->'zip_follow_nested') IS DISTINCT FROM 'boolean'
   THEN RAISE EXCEPTION 'Ongeldige scaninstellingen'; END IF;
 FOREACH k IN ARRAY ARRAY['days','pages','throttle','zip_max_mb'] LOOP
   IF jsonb_typeof(v->k) IS DISTINCT FROM 'number' THEN RAISE EXCEPTION 'Scanlimieten moeten getallen zijn'; END IF;
 END LOOP;
 IF v->>'days' !~ '^[0-9]+$' OR v->>'pages' !~ '^[0-9]+$' OR (v->>'days')::numeric>36500
   OR (v->>'pages')::numeric NOT BETWEEN 1 AND 10000 OR (v->>'throttle')::numeric NOT BETWEEN 0 AND 60
   OR (v->>'zip_max_mb')::numeric NOT BETWEEN 0.001 AND 10240
   OR (v ? 'openai_model' AND (jsonb_typeof(v->'openai_model')<>'string' OR length(trim(v->>'openai_model')) NOT BETWEEN 1 AND 100))
   THEN RAISE EXCEPTION 'Ongeldige scanlimieten'; END IF;
END $$;

CREATE FUNCTION public.scanner_admin_list() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path='' AS $$
BEGIN
 IF NOT public.scanner_is_admin() THEN RAISE EXCEPTION 'Alleen voor beheerders' USING errcode='42501'; END IF;
 RETURN coalesce((SELECT jsonb_agg(to_jsonb(s) || jsonb_build_object(
   'retrieved_through',c.retrieved_through,'last_completed_day',c.last_completed_day,
   'latest_run',(SELECT to_jsonb(r)-'error' FROM scanner.runs r WHERE r.company_id=s.company_id ORDER BY started_at DESC LIMIT 1))
   ORDER BY s.definition->>'name') FROM scanner.settings s LEFT JOIN scanner.companies c USING(company_id)), '[]'::jsonb);
END $$;

CREATE FUNCTION public.scanner_admin_save(cid text, definition jsonb, expected_revision integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $$
DECLARE n integer;
BEGIN
 IF NOT public.scanner_is_admin() THEN RAISE EXCEPTION 'Alleen voor beheerders' USING errcode='42501'; END IF;
 PERFORM scanner.validate_definition(cid,definition);
 IF expected_revision=0 THEN
   INSERT INTO scanner.settings(company_id,definition,updated_by) VALUES(cid,definition,auth.uid()) ON CONFLICT DO NOTHING;
   GET DIAGNOSTICS n=ROW_COUNT;
 ELSE
   UPDATE scanner.settings s SET definition=scanner_admin_save.definition, revision=s.revision+1,updated_at=now(),updated_by=auth.uid()
     WHERE s.company_id=cid AND s.revision=expected_revision;
   GET DIAGNOSTICS n=ROW_COUNT;
 END IF;
 IF n<>1 THEN RAISE EXCEPTION 'Configuratie is elders gewijzigd; herlaad eerst' USING errcode='40001'; END IF;
 INSERT INTO scanner.settings_history(company_id,revision,definition,changed_by)
   SELECT company_id,revision,s.definition,auth.uid() FROM scanner.settings s WHERE company_id=cid;
END $$;

CREATE FUNCTION public.scanner_admin_request(cid text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $$
BEGIN
 IF NOT public.scanner_is_admin() THEN RAISE EXCEPTION 'Alleen voor beheerders' USING errcode='42501'; END IF;
 UPDATE scanner.settings SET requested_at=clock_timestamp() WHERE company_id=cid;
 IF NOT FOUND THEN RAISE EXCEPTION 'Bedrijf niet gevonden'; END IF;
END $$;
CREATE FUNCTION public.scanner_admin_customers() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path='' AS $$
BEGIN
 IF NOT public.scanner_is_admin() THEN RAISE EXCEPTION 'Alleen voor beheerders' USING errcode='42501'; END IF;
 RETURN coalesce((SELECT jsonb_agg(public.admin_export_config(c.id) ORDER BY c.company_name)
   FROM public.companies c JOIN public.search_profiles s ON s.company_id=c.id WHERE s.onboarding_completed), '[]'::jsonb);
END $$;
CREATE FUNCTION public.scanner_admin_health() RETURNS timestamptz
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path='' AS $$
BEGIN
 IF NOT public.scanner_is_admin() THEN RAISE EXCEPTION 'Alleen voor beheerders' USING errcode='42501'; END IF;
 RETURN (SELECT checked_at FROM scanner.scheduler_health WHERE singleton);
END $$;
REVOKE ALL ON FUNCTION scanner.validate_definition(text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.scanner_is_admin(),public.scanner_admin_list(),public.scanner_admin_save(text,jsonb,integer),public.scanner_admin_request(text) FROM PUBLIC,anon;
GRANT EXECUTE ON FUNCTION public.scanner_is_admin(),public.scanner_admin_list(),public.scanner_admin_save(text,jsonb,integer),public.scanner_admin_request(text) TO authenticated;
REVOKE ALL ON FUNCTION public.scanner_admin_customers() FROM PUBLIC,anon;
GRANT EXECUTE ON FUNCTION public.scanner_admin_customers() TO authenticated;
REVOKE ALL ON FUNCTION public.scanner_admin_health() FROM PUBLIC,anon;
GRANT EXECUTE ON FUNCTION public.scanner_admin_health() TO authenticated;
NOTIFY pgrst,'reload schema';
COMMIT;
