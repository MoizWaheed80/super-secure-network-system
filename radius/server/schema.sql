-- Super Radius database. Safe to run again: tables are kept, functions and views are replaced.
CREATE TABLE IF NOT EXISTS settings (key text PRIMARY KEY, value text NOT NULL);
INSERT INTO settings VALUES
  ('interim_seconds', '300'),     -- how often the router reports usage
  ('expired_pool', ''),           -- blank: expired customers are refused. A pool name: they are let in on that pool
  ('expired_rate', '256k/256k')   -- speed for expired customers when a pool is set
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS nas (
  id serial PRIMARY KEY, nasname text NOT NULL UNIQUE, shortname text NOT NULL,
  type text NOT NULL DEFAULT 'mikrotik', secret text NOT NULL, server text, coa_port int NOT NULL DEFAULT 1700);

CREATE TABLE IF NOT EXISTS profiles (
  id serial PRIMARY KEY, name text NOT NULL UNIQUE,
  down_kbps int NOT NULL CHECK (down_kbps > 0), up_kbps int NOT NULL CHECK (up_kbps > 0),
  pool text, price numeric(12,2) NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS customers (
  id serial PRIMARY KEY,
  username text NOT NULL UNIQUE CHECK (username = lower(btrim(username)) AND username <> ''),
  password text CHECK (password <> ''),   -- empty (NULL) means not known yet, and no login works; readable on purpose: CHAP and MS-CHAP logins need it
  profile_id int NOT NULL REFERENCES profiles, enabled boolean NOT NULL DEFAULT true,
  expires_at timestamptz,                          -- empty: never expires
  static_ip inet, mac_lock text, max_sessions int NOT NULL DEFAULT 1 CHECK (max_sessions > 0),
  full_name text, phone text, address text, notes text, created_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS sessions (
  id bigserial PRIMARY KEY, session_key text NOT NULL UNIQUE, session_id text NOT NULL, username text NOT NULL,
  nas inet NOT NULL, port text, service text, mac text, ip inet,
  started_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, stopped_at timestamptz,
  seconds bigint NOT NULL DEFAULT 0, up_bytes bigint NOT NULL DEFAULT 0, down_bytes bigint NOT NULL DEFAULT 0, cause text);
CREATE INDEX IF NOT EXISTS sessions_open ON sessions (username) WHERE stopped_at IS NULL;
CREATE INDEX IF NOT EXISTS sessions_user ON sessions (username, started_at);

CREATE TABLE IF NOT EXISTS usage_daily (
  username text NOT NULL, day date NOT NULL, up_bytes bigint NOT NULL DEFAULT 0, down_bytes bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (username, day));

CREATE TABLE IF NOT EXISTS auth_log (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), username text, mac text, nas text, accepted boolean, reason text);
CREATE INDEX IF NOT EXISTS auth_log_at ON auth_log (at);

-- The web panel: who may sign in, and what they changed.
CREATE TABLE IF NOT EXISTS panel_users (
  id serial PRIMARY KEY, username text NOT NULL UNIQUE CHECK (username = lower(btrim(username)) AND username <> ''), password_hash text NOT NULL,
  role text NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'viewer')), enabled boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS panel_sessions (
  token_hash text PRIMARY KEY, user_id int NOT NULL REFERENCES panel_users ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(), seen_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS panel_tries (at timestamptz NOT NULL DEFAULT now(), username text, ip text);
CREATE TABLE IF NOT EXISTS panel_log (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), who text, event text NOT NULL, detail text, ip text);

-- Managers are panel users with a balance. An empty manager_id means the customer belongs to the main office.
ALTER TABLE panel_users DROP CONSTRAINT IF EXISTS panel_users_role_check;
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'viewer')),
  ADD COLUMN IF NOT EXISTS parent_id int REFERENCES panel_users, ADD COLUMN IF NOT EXISTS full_name text, ADD COLUMN IF NOT EXISTS phone text,
  ADD COLUMN IF NOT EXISTS discount_rate numeric(5,2) NOT NULL DEFAULT 0 CHECK (discount_rate BETWEEN 0 AND 100),
  ADD COLUMN IF NOT EXISTS balance numeric(14,2) NOT NULL DEFAULT 0 CHECK (balance >= 0),
  ADD COLUMN IF NOT EXISTS debt numeric(14,2) NOT NULL DEFAULT 0 CHECK (debt >= 0);
ALTER TABLE customers ALTER COLUMN password DROP NOT NULL;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS manager_id int REFERENCES panel_users;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS vat numeric(5,2) NOT NULL DEFAULT 0 CHECK (vat BETWEEN 0 AND 100),
  ADD COLUMN IF NOT EXISTS period_amount int NOT NULL DEFAULT 1 CHECK (period_amount > 0),
  ADD COLUMN IF NOT EXISTS period_unit text NOT NULL DEFAULT 'months' CHECK (period_unit IN ('months', 'days'));

CREATE SEQUENCE IF NOT EXISTS invoice_number;
CREATE TABLE IF NOT EXISTS invoices (
  id serial PRIMARY KEY, number text NOT NULL UNIQUE DEFAULT 'INV-' || lpad(nextval('invoice_number')::text, 6, '0'),
  customer_id int NOT NULL REFERENCES customers, manager_id int REFERENCES panel_users, created_at timestamptz NOT NULL DEFAULT now(), created_by text NOT NULL,
  items jsonb NOT NULL, subtotal numeric(12,2) NOT NULL, discount numeric(12,2) NOT NULL DEFAULT 0, vat numeric(12,2) NOT NULL DEFAULT 0, total numeric(12,2) NOT NULL,
  CHECK (total = subtotal - discount + vat AND discount BETWEEN 0 AND subtotal),
  due date, paid_at timestamptz, method text, cancelled_at timestamptz, note text);
CREATE INDEX IF NOT EXISTS invoices_customer ON invoices (customer_id);

CREATE TABLE IF NOT EXISTS activations (
  id serial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), customer_id int NOT NULL REFERENCES customers, manager_id int REFERENCES panel_users,
  profile_id int NOT NULL REFERENCES profiles, user_price numeric(12,2) NOT NULL, cost numeric(12,2) NOT NULL,
  old_expires_at timestamptz, new_expires_at timestamptz NOT NULL, invoice_id int REFERENCES invoices, created_by text NOT NULL,
  refunded_at timestamptz, request_key text NOT NULL, UNIQUE (request_key, customer_id));

-- Every change of a manager's balance. The panel can add lines but never change or remove them.
CREATE TABLE IF NOT EXISTS journal (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), manager_id int NOT NULL REFERENCES panel_users,
  operation text NOT NULL, amount numeric(14,2) NOT NULL, balance numeric(14,2) NOT NULL, debt numeric(14,2) NOT NULL, detail text, who text NOT NULL);
CREATE INDEX IF NOT EXISTS journal_manager ON journal (manager_id, id);

-- FreeRADIUS sends unusual characters as =XX. This turns them back.
CREATE OR REPLACE FUNCTION decode_name(v text) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE out bytea := ''; i int := 1;
BEGIN
  IF v !~ '=[0-9A-F]{2}' THEN RETURN v; END IF;
  WHILE i <= length(v) LOOP
    IF substr(v, i, 3) ~ '^=[0-9A-F]{2}$' THEN out := out || decode(substr(v, i + 1, 2), 'hex'); i := i + 3;
    ELSE out := out || convert_to(substr(v, i, 1), 'UTF8'); i := i + 1; END IF;
  END LOOP;
  RETURN convert_from(out, 'UTF8');
EXCEPTION WHEN OTHERS THEN RETURN v;
END $$;

-- The customer a login name belongs to. While both servers run, a home router says NAME@sr to choose this server.
CREATE OR REPLACE FUNCTION who(v text) RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE n text := lower(decode_name(v));
BEGIN
  IF n LIKE '_%@sr' AND NOT EXISTS (SELECT 1 FROM customers WHERE username = n) THEN RETURN left(n, -3); END IF;
  RETURN n;
END $$;

ALTER TABLE sessions ADD COLUMN IF NOT EXISTS login text;   -- the name exactly as the router knows it, needed to disconnect

CREATE OR REPLACE FUNCTION setting(k text) RETURNS text LANGUAGE sql STABLE AS $$ SELECT value FROM settings WHERE key = k $$;

-- Sessions the router has reported on recently. Three missed reports means the session is gone.
CREATE OR REPLACE VIEW online AS SELECT * FROM sessions
  WHERE stopped_at IS NULL AND updated_at > now() - make_interval(secs => 3 * setting('interim_seconds')::int + 60);

-- May this customer connect? The password is checked afterwards by FreeRADIUS.
CREATE OR REPLACE FUNCTION login_check(p_user text, p_mac text) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE c customers;
BEGIN
  SELECT * INTO c FROM customers WHERE username = who(p_user);
  IF NOT FOUND THEN RETURN 'unknown username'; END IF;
  IF NOT c.enabled THEN RETURN 'disabled'; END IF;
  IF c.password IS NULL THEN RETURN 'no password saved'; END IF;
  IF c.mac_lock IS NOT NULL AND upper(c.mac_lock) IS DISTINCT FROM upper(p_mac) THEN RETURN 'wrong device'; END IF;
  -- The same device may always reconnect, so a power cut never locks a customer out.
  IF (SELECT count(*) FROM online o WHERE o.username = c.username AND o.mac IS DISTINCT FROM upper(p_mac)) >= c.max_sessions
    THEN RETURN 'already online'; END IF;
  IF c.expires_at <= now() THEN RETURN CASE WHEN setting('expired_pool') = '' THEN 'expired' ELSE 'expired pool' END; END IF;
  RETURN 'ok';
END $$;

CREATE OR REPLACE VIEW radcheck AS
  SELECT id, username, 'Cleartext-Password'::text AS attribute, password AS value, ':='::text AS op FROM customers WHERE enabled AND password IS NOT NULL;

-- What the router is told. Speeds are upload/download, the order MikroTik expects.
CREATE OR REPLACE VIEW radreply AS
  WITH c AS (SELECT c.*, p.down_kbps, p.up_kbps, p.pool, coalesce(c.expires_at <= now(), false) AS expired
             FROM customers c JOIN profiles p ON p.id = c.profile_id)
  SELECT id, username, 'Mikrotik-Rate-Limit'::text AS attribute,
         CASE WHEN expired THEN setting('expired_rate') ELSE up_kbps || 'k/' || down_kbps || 'k' END AS value, ':='::text AS op FROM c
  UNION ALL SELECT id, username, 'Acct-Interim-Interval', setting('interim_seconds'), ':=' FROM c
  UNION ALL SELECT id, username, 'Session-Timeout', least(greatest(ceil(extract(epoch FROM expires_at - now())), 1), 2000000000)::bigint::text, ':='
         FROM c WHERE NOT expired AND expires_at IS NOT NULL
  UNION ALL SELECT id, username, 'Framed-IP-Address', host(static_ip), ':=' FROM c WHERE NOT expired AND static_ip IS NOT NULL
  UNION ALL SELECT id, username, 'Framed-Pool', CASE WHEN expired THEN setting('expired_pool') ELSE pool END, ':='
         FROM c WHERE CASE WHEN expired THEN setting('expired_pool') <> '' ELSE static_ip IS NULL AND pool <> '' END;

-- One report from the router. Counters are running totals, so a repeated or missed report never miscounts.
CREATE OR REPLACE FUNCTION accounting(p_status text, p_key text, p_sid text, p_user text, p_nas text, p_port text, p_service text,
  p_mac text, p_ip text, p_seconds text, p_up_giga text, p_up text, p_down_giga text, p_down text, p_cause text) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  s sessions; u text := who(p_user); m text := nullif(upper(p_mac), ''); secs bigint := coalesce(nullif(p_seconds, ''), '0')::bigint;
  up bigint := (coalesce(nullif(p_up_giga, ''), '0')::bigint << 32) + coalesce(nullif(p_up, ''), '0')::bigint;
  down bigint := (coalesce(nullif(p_down_giga, ''), '0')::bigint << 32) + coalesce(nullif(p_down, ''), '0')::bigint;
  d_up bigint; d_down bigint;
BEGIN
  IF p_status IN ('Accounting-On', 'Accounting-Off') THEN
    UPDATE sessions SET stopped_at = now(), cause = 'Router restarted' WHERE nas = p_nas::inet AND stopped_at IS NULL;
    RETURN 1;
  END IF;
  IF p_status NOT IN ('Start', 'Interim-Update', 'Stop') OR p_key = '' OR u = '' THEN RETURN 1; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(u, 0));
  SELECT * INTO s FROM sessions WHERE session_key = p_key FOR UPDATE;
  -- After a restart the router can hand out an old session number again. Keep the old record and start a new one.
  -- A Start sent twice comes within seconds, so a Start for a session that ended or was already counting is a new one.
  IF FOUND AND (s.started_at < now() - make_interval(secs => secs + 600) OR p_status = 'Start' AND (s.stopped_at < now() - interval '20 seconds' OR s.stopped_at IS NULL AND s.seconds > 0)) THEN
    UPDATE sessions SET session_key = session_key || ':' || id, stopped_at = coalesce(stopped_at, updated_at), cause = coalesce(cause, 'Lost') WHERE id = s.id;
    s := NULL;
  END IF;
  IF s.id IS NULL THEN
    INSERT INTO sessions (session_key, session_id, username, nas, port, service, mac, ip, started_at, updated_at, login)
      VALUES (p_key, p_sid, u, p_nas::inet, p_port, p_service, m, nullif(p_ip, '')::inet, now() - make_interval(secs => secs), now(), decode_name(p_user)) RETURNING * INTO s;
    UPDATE sessions SET stopped_at = now(), cause = 'Reconnected'
      WHERE username = u AND mac = m AND nas = s.nas AND stopped_at IS NULL AND id <> s.id AND started_at <= s.started_at;
  END IF;
  d_up := greatest(up - s.up_bytes, 0); d_down := greatest(down - s.down_bytes, 0);
  UPDATE sessions SET updated_at = now(), seconds = greatest(seconds, secs), up_bytes = greatest(up_bytes, up), down_bytes = greatest(down_bytes, down),
    ip = coalesce(nullif(p_ip, '')::inet, ip),
    stopped_at = CASE WHEN p_status = 'Stop' THEN coalesce(CASE WHEN cause = 'Lost' THEN NULL ELSE stopped_at END, now())
                      WHEN cause = 'Lost' THEN NULL ELSE stopped_at END,
    cause = CASE WHEN p_status = 'Stop' THEN coalesce(nullif(p_cause, ''), 'Stopped') WHEN cause = 'Lost' THEN NULL ELSE cause END
    WHERE id = s.id;
  IF d_up + d_down > 0 THEN
    INSERT INTO usage_daily VALUES (u, current_date, d_up, d_down)
      ON CONFLICT (username, day) DO UPDATE SET up_bytes = usage_daily.up_bytes + excluded.up_bytes, down_bytes = usage_daily.down_bytes + excluded.down_bytes;
  END IF;
  RETURN 1;
END $$;

CREATE OR REPLACE FUNCTION log_login(p_user text, p_mac text, p_nas text, p_ok boolean, p_reason text) RETURNS int
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  INSERT INTO auth_log (username, mac, nas, accepted, reason) VALUES (who(p_user), nullif(upper(p_mac), ''), p_nas, p_ok, p_reason); SELECT 1 $$;

-- Run every few minutes.
CREATE OR REPLACE FUNCTION maintain() RETURNS void LANGUAGE sql AS $$
  UPDATE sessions SET stopped_at = updated_at, cause = 'Lost' WHERE stopped_at IS NULL
    AND updated_at <= now() - make_interval(secs => 3 * setting('interim_seconds')::int + 60);
  DELETE FROM auth_log WHERE at < now() - interval '30 days';
  DELETE FROM panel_tries WHERE at < now() - interval '1 day';
  DELETE FROM panel_sessions WHERE seen_at < now() - interval '1 day' $$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT SELECT ON nas, radcheck, radreply TO freeradius;
GRANT EXECUTE ON FUNCTION decode_name, who, setting, login_check, accounting, log_login TO freeradius;
GRANT SELECT ON settings TO freeradius;

GRANT SELECT, INSERT, UPDATE ON customers, profiles TO srpanel;
GRANT SELECT, UPDATE ON settings TO srpanel;
GRANT SELECT, INSERT, UPDATE ON panel_users, invoices, activations TO srpanel;
GRANT SELECT, INSERT ON journal TO srpanel;
GRANT SELECT ON nas, sessions, usage_daily, auth_log, online TO srpanel;
GRANT SELECT, INSERT, UPDATE, DELETE ON panel_sessions TO srpanel;
GRANT SELECT, INSERT, DELETE ON panel_tries TO srpanel;
GRANT SELECT, INSERT ON panel_log TO srpanel;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO srpanel;
GRANT EXECUTE ON FUNCTION setting TO srpanel;
