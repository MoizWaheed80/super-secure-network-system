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
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'viewer', 'staff')),
  ADD COLUMN IF NOT EXISTS parent_id int REFERENCES panel_users, ADD COLUMN IF NOT EXISTS full_name text, ADD COLUMN IF NOT EXISTS phone text,
  ADD COLUMN IF NOT EXISTS discount_rate numeric(5,2) NOT NULL DEFAULT 0 CHECK (discount_rate BETWEEN 0 AND 100),
  ADD COLUMN IF NOT EXISTS balance numeric(14,2) NOT NULL DEFAULT 0 CHECK (balance >= 0),
  ADD COLUMN IF NOT EXISTS debt numeric(14,2) NOT NULL DEFAULT 0 CHECK (debt >= 0);
ALTER TABLE customers ALTER COLUMN password DROP NOT NULL;
ALTER TABLE customers ADD COLUMN IF NOT EXISTS manager_id int REFERENCES panel_users;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS vat numeric(5,2) NOT NULL DEFAULT 0 CHECK (vat BETWEEN 0 AND 100),
  ADD COLUMN IF NOT EXISTS period_amount int NOT NULL DEFAULT 1 CHECK (period_amount > 0),
  ADD COLUMN IF NOT EXISTS period_unit text NOT NULL DEFAULT 'months' CHECK (period_unit IN ('months', 'days'));

-- Everything a profile (internet plan) can do. 0 or empty always means "not used".
ALTER TABLE profiles DROP CONSTRAINT IF EXISTS profiles_period_unit_check;
ALTER TABLE profiles ADD CONSTRAINT profiles_period_unit_check CHECK (period_unit IN ('months', 'days', 'hours')),
  ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true,                 -- off: nobody new gets it and it cannot be renewed; customers on it keep their internet
  ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'Prepaid' CHECK (kind IN ('Prepaid', 'Postpaid', 'Expired')),   -- Expired: only for customers whose own profile ended
  ADD COLUMN IF NOT EXISTS description text,
  ADD COLUMN IF NOT EXISTS limit_time boolean NOT NULL DEFAULT true,
  ADD COLUMN IF NOT EXISTS limit_secs bigint NOT NULL DEFAULT 0 CHECK (limit_secs >= 0),
  ADD COLUMN IF NOT EXISTS limit_down bigint NOT NULL DEFAULT 0 CHECK (limit_down >= 0),
  ADD COLUMN IF NOT EXISTS limit_up bigint NOT NULL DEFAULT 0 CHECK (limit_up >= 0),
  ADD COLUMN IF NOT EXISTS limit_total bigint NOT NULL DEFAULT 0 CHECK (limit_total >= 0),
  ADD COLUMN IF NOT EXISTS daily_down bigint NOT NULL DEFAULT 0 CHECK (daily_down >= 0),
  ADD COLUMN IF NOT EXISTS daily_up bigint NOT NULL DEFAULT 0 CHECK (daily_up >= 0),
  ADD COLUMN IF NOT EXISTS daily_total bigint NOT NULL DEFAULT 0 CHECK (daily_total >= 0),
  ADD COLUMN IF NOT EXISTS daily_secs bigint NOT NULL DEFAULT 0 CHECK (daily_secs >= 0),
  ADD COLUMN IF NOT EXISTS daily_then text NOT NULL DEFAULT 'stop' CHECK (daily_then IN ('stop', 'slow')),
  ADD COLUMN IF NOT EXISTS slow_down_kbps int NOT NULL DEFAULT 0 CHECK (slow_down_kbps >= 0),
  ADD COLUMN IF NOT EXISTS slow_up_kbps int NOT NULL DEFAULT 0 CHECK (slow_up_kbps >= 0),
  ADD COLUMN IF NOT EXISTS burst int[] NOT NULL DEFAULT '{}' CHECK (cardinality(burst) IN (0, 6)),   -- down, up, threshold down, threshold up (kbps), seconds down, seconds up
  ADD COLUMN IF NOT EXISTS priority int NOT NULL DEFAULT 0 CHECK (priority BETWEEN 0 AND 8),
  ADD COLUMN IF NOT EXISTS address_list text,
  ADD COLUMN IF NOT EXISTS qos_in text, ADD COLUMN IF NOT EXISTS qos_out text,
  ADD COLUMN IF NOT EXISTS next_profile_id int REFERENCES profiles,               -- what a customer gets after this one ended
  ADD COLUMN IF NOT EXISTS expired_pool text,
  ADD COLUMN IF NOT EXISTS end_time time,                                         -- always end at this hour
  ADD COLUMN IF NOT EXISTS grace_days int NOT NULL DEFAULT 0 CHECK (grace_days BETWEEN 0 AND 60),
  ADD COLUMN IF NOT EXISTS month_day int NOT NULL DEFAULT 0 CHECK (month_day BETWEEN 0 AND 28),
  ADD COLUMN IF NOT EXISTS max_price numeric(12,2) NOT NULL DEFAULT 0 CHECK (max_price >= 0),
  ADD COLUMN IF NOT EXISTS allowed_managers int[] NOT NULL DEFAULT '{}',          -- empty: everyone may sell it
  ADD COLUMN IF NOT EXISTS pay_days int NOT NULL DEFAULT 0 CHECK (pay_days BETWEEN 0 AND 90),
  ADD COLUMN IF NOT EXISTS allow_loan boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS allow_refund boolean NOT NULL DEFAULT true,
  ADD COLUMN IF NOT EXISTS carry boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS points int NOT NULL DEFAULT 0 CHECK (points >= 0),
  ADD COLUMN IF NOT EXISTS points_price int NOT NULL DEFAULT 0 CHECK (points_price >= 0),
  ADD COLUMN IF NOT EXISTS free_hours int NOT NULL DEFAULT 0 CHECK (free_hours >= 0),
  ADD COLUMN IF NOT EXISTS free_bytes bigint NOT NULL DEFAULT 0 CHECK (free_bytes >= 0),
  ADD COLUMN IF NOT EXISTS free_secs bigint NOT NULL DEFAULT 0 CHECK (free_secs >= 0);

-- Speed rules of a profile: at these hours, on these days, once this much was used today. The rule with the highest amount wins, then the newest.
CREATE TABLE IF NOT EXISTS profile_rules (
  id serial PRIMARY KEY, profile_id int NOT NULL REFERENCES profiles ON DELETE CASCADE, name text NOT NULL,
  from_time time NOT NULL DEFAULT '00:00', to_time time NOT NULL DEFAULT '00:00',   -- the same twice: all day. An end before the start runs past midnight
  days int[] NOT NULL DEFAULT '{0,1,2,3,4,5,6}', used_bytes bigint NOT NULL DEFAULT 0 CHECK (used_bytes >= 0),
  target text NOT NULL CHECK (target IN ('speed', 'stop', 'pool')), down_kbps int NOT NULL DEFAULT 0, up_kbps int NOT NULL DEFAULT 0,
  burst int[] NOT NULL DEFAULT '{}' CHECK (cardinality(burst) IN (0, 6)), pool text,
  CHECK (target <> 'speed' OR down_kbps > 0 AND up_kbps > 0), CHECK (target <> 'pool' OR pool <> ''));
-- Extra settings sent to the router at login.
CREATE TABLE IF NOT EXISTS profile_attributes (
  id serial PRIMARY KEY, profile_id int NOT NULL REFERENCES profiles ON DELETE CASCADE, attribute text NOT NULL, value text NOT NULL CHECK (value <> ''), enabled boolean NOT NULL DEFAULT true);

-- What the customer used since the last renewal. "trial" is the free start before the first renewal.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS used_down bigint NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS used_up bigint NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS used_secs bigint NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS extra_bytes bigint NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS trial boolean NOT NULL DEFAULT false, ADD COLUMN IF NOT EXISTS points int NOT NULL DEFAULT 0 CHECK (points >= 0);
ALTER TABLE usage_daily ADD COLUMN IF NOT EXISTS seconds bigint NOT NULL DEFAULT 0;
-- What each open connection was given, so a change is sent to the router only once.
CREATE TABLE IF NOT EXISTS session_given (session_id bigint PRIMARY KEY REFERENCES sessions ON DELETE CASCADE, mode text NOT NULL, rate text, pool text, list text);

-- Staff. A role is a named set of ticks. A person can have their own ticks instead (perms).
CREATE TABLE IF NOT EXISTS roles (
  id serial PRIMARY KEY, name text NOT NULL UNIQUE CHECK (name <> ''), kind text NOT NULL CHECK (kind IN ('manager', 'staff')), perms text[] NOT NULL DEFAULT '{}', key text UNIQUE);
INSERT INTO roles (key, name, kind, perms) VALUES
  ('manager', 'Manager', 'manager', '{users.view,users.add,users.edit,users.password,users.renew,users.onoff,users.disconnect,profiles.view,bills.view,bills.add,bills.pay,renewals.view,sales.view,reports.view,log.view,managers.view}'),
  ('cashier', 'Cashier', 'staff', '{users.view,users.renew,profiles.view,bills.view,bills.add,bills.pay,renewals.view}'),
  ('support', 'Support', 'staff', '{users.view,users.edit,users.password,users.onoff,users.disconnect,profiles.view,reports.view,routers.view}'),
  ('look', 'Can look only', 'staff', '{users.view,profiles.view,bills.view,renewals.view,sales.view,reports.view,log.view,managers.view,routers.view}')
ON CONFLICT DO NOTHING;
ALTER TABLE panel_users DROP CONSTRAINT IF EXISTS panel_users_role_check;
UPDATE panel_users SET role = 'staff' WHERE role = 'viewer';
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'staff')),
  ADD COLUMN IF NOT EXISTS role_id int REFERENCES roles, ADD COLUMN IF NOT EXISTS perms text[], ADD COLUMN IF NOT EXISTS email text UNIQUE CHECK (email = lower(btrim(email)) AND email LIKE '%_@_%'),
  ADD COLUMN IF NOT EXISTS must_change boolean NOT NULL DEFAULT false, ADD COLUMN IF NOT EXISTS last_login timestamptz, ADD COLUMN IF NOT EXISTS notes text,
  ADD COLUMN IF NOT EXISTS debt_limit numeric(14,2) NOT NULL DEFAULT 0 CHECK (debt_limit >= 0), ADD COLUMN IF NOT EXISTS max_users int NOT NULL DEFAULT 0 CHECK (max_users >= 0);
-- Accounts from before roles existed, and managers made by an import, get the ready-made role.
CREATE OR REPLACE FUNCTION default_role() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.role = 'admin' THEN NEW.role_id := NULL; NEW.perms := NULL;
  ELSIF NEW.role_id IS NULL THEN SELECT id INTO NEW.role_id FROM roles WHERE key = CASE NEW.role WHEN 'manager' THEN 'manager' ELSE 'look' END; END IF;
  RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER default_role BEFORE INSERT OR UPDATE ON panel_users FOR EACH ROW EXECUTE FUNCTION default_role();
UPDATE panel_users SET role_id = NULL WHERE role <> 'admin' AND role_id IS NULL;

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

ALTER TABLE activations ALTER COLUMN new_expires_at DROP NOT NULL;   -- empty: the profile has no end date
ALTER TABLE activations ADD COLUMN IF NOT EXISTS loan numeric(12,2) NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS points int NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS before jsonb;   -- the customer's counters just before, so a refund can put them back
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS paid_by text;   -- who took the money
UPDATE invoices SET paid_by = created_by WHERE paid_at IS NOT NULL AND paid_by IS NULL;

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

-- While customers move here in groups (setting "moving" = 1), a plain name is ours only once it is marked as moved. NAME@sr is always ours.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS moved_at timestamptz;

CREATE OR REPLACE FUNCTION setting(k text) RETURNS text LANGUAGE sql STABLE AS $$ SELECT value FROM settings WHERE key = k $$;

-- Sessions the router has reported on recently. Three missed reports means the session is gone.
CREATE OR REPLACE VIEW online AS SELECT * FROM sessions
  WHERE stopped_at IS NULL AND updated_at > now() - make_interval(secs => 3 * setting('interim_seconds')::int + 60);

-- A speed the way MikroTik reads it: upload/download, then the short boost (limit, threshold, seconds) and the priority.
CREATE OR REPLACE FUNCTION speed_text(p_down int, p_up int, b int[], p_priority int) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT p_up || 'k/' || p_down || 'k' || CASE
    WHEN cardinality(b) = 6 THEN format(' %sk/%sk %sk/%sk %s/%s', b[2], b[1], b[4], b[3], b[6], b[5]) || CASE WHEN p_priority > 0 THEN ' ' || p_priority ELSE '' END
    WHEN p_priority > 0 THEN ' 0/0 0/0 0/0 ' || p_priority ELSE '' END $$;

-- What a customer gets at this moment. The login, the router update and the panel all use this one answer.
-- mode: normal, slow (daily limit), rule:N, or ended (the profile is over but they may still connect). When allowed is false, mode says why.
CREATE OR REPLACE FUNCTION plan_now(p_username text, OUT allowed boolean, OUT mode text, OUT rate text, OUT pool text, OUT list text, OUT profile_id int, OUT left_secs bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE
  c customers; p profiles; n profiles; d usage_daily; r profile_rules; l_total bigint; l_secs bigint; over text; today bigint; t time := localtime; dow int := extract(dow FROM now());
BEGIN
  SELECT * INTO c FROM customers WHERE username = p_username;
  IF NOT FOUND THEN allowed := false; mode := 'unknown username'; RETURN; END IF;
  SELECT * INTO p FROM profiles WHERE id = c.profile_id;
  profile_id := p.id; allowed := false;
  IF NOT c.enabled THEN mode := 'disabled'; RETURN; END IF;
  l_total := CASE WHEN c.trial AND p.free_bytes > 0 THEN p.free_bytes ELSE p.limit_total END;
  l_secs := CASE WHEN c.trial AND p.free_secs > 0 THEN p.free_secs ELSE p.limit_secs END;
  over := CASE WHEN c.expires_at + make_interval(days => p.grace_days) <= now() THEN 'expired'
    WHEN l_total > 0 AND c.used_down + c.used_up >= l_total + c.extra_bytes OR p.limit_down > 0 AND c.used_down >= p.limit_down + c.extra_bytes OR p.limit_up > 0 AND c.used_up >= p.limit_up + c.extra_bytes THEN 'data used up'
    WHEN l_secs > 0 AND c.used_secs >= l_secs THEN 'online time used up' END;
  IF over IS NOT NULL THEN
    pool := coalesce(nullif(p.expired_pool, ''), nullif(setting('expired_pool'), ''));
    IF p.next_profile_id IS NOT NULL THEN
      SELECT * INTO n FROM profiles WHERE id = p.next_profile_id;
      profile_id := n.id; rate := speed_text(n.down_kbps, n.up_kbps, n.burst, n.priority); list := nullif(n.address_list, ''); pool := coalesce(nullif(p.expired_pool, ''), nullif(n.pool, ''), pool);
    ELSIF pool IS NOT NULL THEN rate := setting('expired_rate');
    ELSE mode := over; RETURN; END IF;
    allowed := true; mode := 'ended'; RETURN;
  END IF;
  SELECT * INTO d FROM usage_daily WHERE username = c.username AND day = current_date;
  today := coalesce(d.down_bytes, 0) + coalesce(d.up_bytes, 0);
  pool := nullif(p.pool, ''); list := nullif(p.address_list, ''); mode := 'normal'; rate := speed_text(p.down_kbps, p.up_kbps, p.burst, p.priority);
  IF p.daily_down > 0 AND d.down_bytes >= p.daily_down OR p.daily_up > 0 AND d.up_bytes >= p.daily_up OR p.daily_total > 0 AND today >= p.daily_total OR p.daily_secs > 0 AND d.seconds >= p.daily_secs THEN
    IF p.daily_then = 'stop' OR p.slow_down_kbps = 0 OR p.slow_up_kbps = 0 THEN mode := 'daily limit reached'; RETURN; END IF;
    mode := 'slow'; rate := speed_text(p.slow_down_kbps, p.slow_up_kbps, '{}', p.priority);
  ELSE
    SELECT * INTO r FROM profile_rules x WHERE x.profile_id = p.id AND today >= x.used_bytes AND CASE
        WHEN x.from_time = x.to_time THEN dow = ANY(x.days)
        WHEN x.from_time < x.to_time THEN dow = ANY(x.days) AND t >= x.from_time AND t < x.to_time
        ELSE dow = ANY(x.days) AND t >= x.from_time OR (dow + 6) % 7 = ANY(x.days) AND t < x.to_time END
      ORDER BY x.used_bytes DESC, x.id DESC LIMIT 1;
    IF FOUND THEN
      IF r.target = 'stop' THEN mode := 'stopped by a speed rule'; RETURN; END IF;
      mode := 'rule:' || r.id;
      IF r.target = 'speed' THEN rate := speed_text(r.down_kbps, r.up_kbps, r.burst, p.priority); ELSE pool := r.pool; END IF;
    END IF;
  END IF;
  allowed := true;
  left_secs := least(extract(epoch FROM c.expires_at + make_interval(days => p.grace_days) - now()), CASE WHEN l_secs > 0 THEN l_secs - c.used_secs END,
    CASE WHEN p.daily_secs > 0 AND mode <> 'slow' AND p.daily_then = 'stop' THEN p.daily_secs - coalesce(d.seconds, 0) END);
END $$;

-- When a renewal that is made now would end. Empty: the profile has no end date. Time that is left is kept.
CREATE OR REPLACE FUNCTION period_end(p profiles, p_old timestamptz, p_grace int) RETURNS timestamptz LANGUAGE plpgsql STABLE AS $$
DECLARE base timestamptz; e timestamptz; long interval; i int := 0;
BEGIN
  IF NOT p.limit_time THEN RETURN NULL; END IF;
  long := CASE p.period_unit WHEN 'months' THEN make_interval(months => p.period_amount) WHEN 'days' THEN make_interval(days => p.period_amount) ELSE make_interval(hours => p.period_amount) END;
  base := greatest(coalesce(p_old, now()), now());
  -- In the extra days after the end, the new period starts on the old end date, so the extra days are not free.
  IF p_old <= now() AND p_old + make_interval(days => p_grace) > now() AND p_old + long > now() THEN base := p_old; END IF;
  IF p.month_day > 0 THEN
    LOOP e := date_trunc('month', base) + make_interval(months => i, days => p.month_day - 1) + coalesce(p.end_time, time '23:59:59'); EXIT WHEN e > base; i := i + 1; END LOOP;
    RETURN e + make_interval(months => p.period_amount - 1);
  END IF;
  e := base + long;
  IF p.end_time IS NOT NULL THEN e := CASE WHEN date_trunc('day', e) + p.end_time < e THEN date_trunc('day', e) + interval '1 day' + p.end_time ELSE date_trunc('day', e) + p.end_time END; END IF;
  RETURN e;
END $$;

INSERT INTO settings VALUES ('moving', '1') ON CONFLICT DO NOTHING;
CREATE OR REPLACE FUNCTION ours(p_user text) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT setting('moving') <> '1' OR lower(decode_name(p_user)) LIKE '_%@sr' OR EXISTS (SELECT 1 FROM customers WHERE username = who(p_user) AND moved_at IS NOT NULL) $$;
CREATE OR REPLACE FUNCTION try_other(p_user text, p_reason text) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT CASE WHEN setting('moving') = '1' AND lower(decode_name(p_user)) NOT LIKE '_%@sr' AND p_reason IN ('wrong password', 'no password saved') THEN 'yes' ELSE 'no' END $$;

-- May this customer connect? The password is checked afterwards by FreeRADIUS.
CREATE OR REPLACE FUNCTION login_check(p_user text, p_mac text) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE c customers;
BEGIN
  IF NOT ours(p_user) THEN RETURN 'not moved'; END IF;
  SELECT * INTO c FROM customers WHERE username = who(p_user);
  IF NOT FOUND THEN RETURN 'unknown username'; END IF;
  IF NOT c.enabled THEN RETURN 'disabled'; END IF;
  IF c.password IS NULL THEN RETURN 'no password saved'; END IF;
  IF c.mac_lock IS NOT NULL AND upper(c.mac_lock) IS DISTINCT FROM upper(p_mac) THEN RETURN 'wrong device'; END IF;
  -- The same device may always reconnect, so a power cut never locks a customer out.
  IF (SELECT count(*) FROM online o WHERE o.username = c.username AND o.mac IS DISTINCT FROM upper(p_mac)) >= c.max_sessions
    THEN RETURN 'already online'; END IF;
  RETURN (SELECT CASE WHEN NOT n.allowed THEN n.mode WHEN n.mode = 'ended' THEN 'expired pool' ELSE 'ok' END FROM plan_now(c.username) n);
END $$;

CREATE OR REPLACE VIEW radcheck AS
  SELECT id, username, 'Cleartext-Password'::text AS attribute, password AS value, ':='::text AS op FROM customers WHERE enabled AND password IS NOT NULL;

-- What the router is told at login.
CREATE OR REPLACE FUNCTION reply_lines(p_username text) RETURNS TABLE (attribute text, value text, op text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  WITH x AS MATERIALIZED (SELECT n.*, c.static_ip, p.qos_in, p.qos_out FROM plan_now(p_username) n JOIN customers c ON c.username = p_username JOIN profiles p ON p.id = n.profile_id WHERE n.allowed)
  SELECT 'Mikrotik-Rate-Limit', rate, ':=' FROM x
  UNION ALL SELECT 'Acct-Interim-Interval', setting('interim_seconds'), ':=' FROM x
  UNION ALL SELECT 'Session-Timeout', least(greatest(left_secs, 1), 2000000000)::text, ':=' FROM x WHERE left_secs IS NOT NULL
  UNION ALL SELECT 'Framed-IP-Address', host(static_ip), ':=' FROM x WHERE static_ip IS NOT NULL AND mode <> 'ended'
  UNION ALL SELECT 'Framed-Pool', pool, ':=' FROM x WHERE pool IS NOT NULL AND (static_ip IS NULL OR mode = 'ended')
  UNION ALL SELECT 'Mikrotik-Address-List', list, ':=' FROM x WHERE list IS NOT NULL
  UNION ALL SELECT 'Cisco-AVPair', 'ip:sub-qos-policy-in=' || qos_in, '+=' FROM x WHERE qos_in <> ''
  UNION ALL SELECT 'Cisco-AVPair', 'ip:sub-qos-policy-out=' || qos_out, '+=' FROM x WHERE qos_out <> ''
  UNION ALL (SELECT a.attribute, a.value, '+=' FROM x JOIN profile_attributes a ON a.profile_id = x.profile_id WHERE a.enabled ORDER BY a.id) $$;
CREATE OR REPLACE VIEW radreply AS SELECT c.id, c.username, r.attribute, r.value, r.op FROM customers c CROSS JOIN LATERAL reply_lines(c.username) r;

-- Adds up what each customer used since the last renewal. It works from the running totals that accounting() keeps, so nothing is counted twice.
CREATE OR REPLACE FUNCTION count_use() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  UPDATE customers SET used_down = used_down + NEW.down_bytes - OLD.down_bytes, used_up = used_up + NEW.up_bytes - OLD.up_bytes, used_secs = used_secs + NEW.seconds - OLD.seconds WHERE username = NEW.username;
  IF NEW.seconds > OLD.seconds THEN
    INSERT INTO usage_daily (username, day, seconds) VALUES (NEW.username, current_date, NEW.seconds - OLD.seconds) ON CONFLICT (username, day) DO UPDATE SET seconds = usage_daily.seconds + excluded.seconds;
  END IF;
  RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER count_use AFTER UPDATE ON sessions FOR EACH ROW WHEN (NEW.down_bytes > OLD.down_bytes OR NEW.up_bytes > OLD.up_bytes OR NEW.seconds > OLD.seconds) EXECUTE FUNCTION count_use();
CREATE OR REPLACE FUNCTION note_given() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  INSERT INTO session_given SELECT NEW.id, n.mode, n.rate, n.pool, n.list FROM plan_now(NEW.username) n WHERE n.allowed; RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER note_given AFTER INSERT ON sessions FOR EACH ROW EXECUTE FUNCTION note_given();

DROP FUNCTION IF EXISTS accounting(text, text, text, text, text, text, text, text, text, text, text, text, text, text, text);
-- One report from the router. Counters are running totals, so a repeated or missed report never miscounts.
CREATE OR REPLACE FUNCTION accounting(p_status text, p_key text, p_sid text, p_user text, p_nas text, p_port text, p_service text,
  p_mac text, p_ip text, p_seconds text, p_up_giga text, p_up text, p_down_giga text, p_down text, p_cause text, p_class text DEFAULT '') RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  s sessions; u text := who(p_user); m text := nullif(upper(p_mac), ''); secs bigint := coalesce(nullif(p_seconds, ''), '0')::bigint;
  up bigint := (coalesce(nullif(p_up_giga, ''), '0')::bigint << 32) + coalesce(nullif(p_up, ''), '0')::bigint;
  down bigint := (coalesce(nullif(p_down_giga, ''), '0')::bigint << 32) + coalesce(nullif(p_down, ''), '0')::bigint;
  d_up bigint; d_down bigint;
BEGIN
  IF p_status IN ('Accounting-On', 'Accounting-Off') THEN
    UPDATE sessions SET stopped_at = now(), cause = 'Router restarted' WHERE nas = p_nas::inet AND stopped_at IS NULL;
    RETURN 1;   -- the router tells each server by itself, also when only a RADIUS line was added
  END IF;
  -- The router repeats our mark for every session that we let in. The others belong to the other server.
  IF setting('moving') = '1' AND coalesce(p_class, '') <> '0x7375706572726164697573' AND lower(decode_name(p_user)) NOT LIKE '_%@sr' THEN RETURN 0; END IF;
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
    stopped_at = CASE WHEN p_status = 'Stop' THEN coalesce(CASE WHEN cause IN ('Lost', 'Router restarted') THEN NULL ELSE stopped_at END, now())
                      WHEN cause IN ('Lost', 'Router restarted') THEN NULL ELSE stopped_at END,
    cause = CASE WHEN p_status = 'Stop' THEN coalesce(nullif(p_cause, ''), 'Stopped') WHEN cause IN ('Lost', 'Router restarted') THEN NULL ELSE cause END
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
GRANT EXECUTE ON FUNCTION decode_name, who, ours, try_other, setting, login_check, accounting, log_login, reply_lines TO freeradius;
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
GRANT EXECUTE ON FUNCTION setting, plan_now, period_end TO srpanel;
GRANT DELETE ON profiles TO srpanel;
GRANT SELECT, INSERT, UPDATE, DELETE ON roles, profile_rules, profile_attributes TO srpanel;
GRANT SELECT ON session_given TO srpanel;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO srpanel;
