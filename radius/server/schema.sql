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
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'viewer', 'staff', 'cashier')),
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
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'staff', 'cashier')),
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

-- Offices. A profile that belongs to one can only be given to users of that office. Deleted people keep their row, so old bills stay whole.
CREATE TABLE IF NOT EXISTS sites (id serial PRIMARY KEY, name text NOT NULL UNIQUE CHECK (name <> ''));
ALTER TABLE panel_users ADD COLUMN IF NOT EXISTS address text, ADD COLUMN IF NOT EXISTS company text, ADD COLUMN IF NOT EXISTS created_by text, ADD COLUMN IF NOT EXISTS points int NOT NULL DEFAULT 0 CHECK (points >= 0),
  ADD COLUMN IF NOT EXISTS site_id int REFERENCES sites, ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
ALTER TABLE panel_sessions ADD COLUMN IF NOT EXISTS see_as int REFERENCES panel_users ON DELETE CASCADE;   -- an admin who looks at the app as someone else
ALTER TABLE customers ADD COLUMN IF NOT EXISTS email text, ADD COLUMN IF NOT EXISTS city text, ADD COLUMN IF NOT EXISTS national_id text, ADD COLUMN IF NOT EXISTS company text, ADD COLUMN IF NOT EXISTS contract_id text,
  ADD COLUMN IF NOT EXISTS created_by text, ADD COLUMN IF NOT EXISTS site_id int REFERENCES sites, ADD COLUMN IF NOT EXISTS auto_renew boolean NOT NULL DEFAULT false, ADD COLUMN IF NOT EXISTS auto_tried_at timestamptz,
  ADD COLUMN IF NOT EXISTS deleted_at timestamptz, ADD COLUMN IF NOT EXISTS deleted_name text, ADD COLUMN IF NOT EXISTS deleted_by text, ADD COLUMN IF NOT EXISTS deleted_on boolean;   -- deleted_on: was it turned on before
ALTER TABLE profiles DROP CONSTRAINT IF EXISTS profiles_daily_then_check;
ALTER TABLE profiles ADD CONSTRAINT profiles_daily_then_check CHECK (daily_then IN ('stop', 'slow', 'profile')),
  ADD COLUMN IF NOT EXISTS daily_next_profile_id int REFERENCES profiles,         -- for the rest of the day, once a daily limit is reached
  ADD COLUMN IF NOT EXISTS quota_then text NOT NULL DEFAULT 'same' CHECK (quota_then IN ('same', 'stop', 'profile')),   -- when the data or hours are used up: the same as at the end date, stop, or another profile
  ADD COLUMN IF NOT EXISTS quota_next_profile_id int REFERENCES profiles,
  ADD COLUMN IF NOT EXISTS ignore_static_ip boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS pool_mode text NOT NULL DEFAULT 'router' CHECK (pool_mode IN ('router', 'server')),   -- who hands out the addresses. server: pool is the name of one of our ip_pools
  ADD COLUMN IF NOT EXISTS in_portal boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS site_id int REFERENCES sites,
  ADD COLUMN IF NOT EXISTS is_private boolean NOT NULL DEFAULT false;             -- only the managers in allowed_managers, and the main office, may sell it
UPDATE profiles SET is_private = true WHERE allowed_managers <> '{}' AND NOT is_private;

-- Prices of a manager. An empty manager_id is the main office, and holds the normal prices. A price that is empty comes from the manager above.
CREATE TABLE IF NOT EXISTS manager_prices (
  manager_id int REFERENCES panel_users ON DELETE CASCADE, profile_id int NOT NULL REFERENCES profiles ON DELETE CASCADE,
  price numeric(12,2) CHECK (price >= 0), user_price numeric(12,2) CHECK (user_price >= 0), UNIQUE NULLS NOT DISTINCT (manager_id, profile_id));

-- Addresses that our server hands out by itself, and who had each one last.
CREATE TABLE IF NOT EXISTS ip_pools (id serial PRIMARY KEY, name text NOT NULL UNIQUE CHECK (name <> ''), first_ip inet NOT NULL, last_ip inet NOT NULL, CHECK (family(first_ip) = 4 AND family(last_ip) = 4 AND last_ip - first_ip BETWEEN 0 AND 65535));
CREATE TABLE IF NOT EXISTS ip_leases (ip inet PRIMARY KEY, username text NOT NULL, at timestamptz NOT NULL DEFAULT now());

-- Requests for help from customers, written down by staff.
CREATE TABLE IF NOT EXISTS tickets (id serial PRIMARY KEY, customer_id int NOT NULL REFERENCES customers ON DELETE CASCADE, subject text NOT NULL, status text NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Answered', 'Finished')),
  priority text NOT NULL DEFAULT 'Normal' CHECK (priority IN ('High', 'Normal', 'Low')), created_at timestamptz NOT NULL DEFAULT now(), created_by text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS ticket_notes (id serial PRIMARY KEY, ticket_id int NOT NULL REFERENCES tickets ON DELETE CASCADE, at timestamptz NOT NULL DEFAULT now(), who text NOT NULL, text text NOT NULL);
CREATE TABLE IF NOT EXISTS extra_time (id serial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), customer_id int NOT NULL REFERENCES customers ON DELETE CASCADE, amount int NOT NULL, unit text NOT NULL, reason text, who text NOT NULL);
CREATE TABLE IF NOT EXISTS backups (name text PRIMARY KEY, bytes bigint NOT NULL, at timestamptz NOT NULL DEFAULT now());
INSERT INTO settings VALUES ('backup_wanted', '') ON CONFLICT DO NOTHING;
-- Help requests are new, so the ready-made roles get their ticks once.
WITH once AS (INSERT INTO settings VALUES ('roles_version', '6') ON CONFLICT DO NOTHING RETURNING 1)
UPDATE roles SET perms = perms || CASE key WHEN 'look' THEN '{tickets.view}'::text[] ELSE '{tickets.view,tickets.edit}' END WHERE key IS NOT NULL AND EXISTS (SELECT 1 FROM once);

-- Billing up to a fixed day of the month (month_day). full: the whole price each time. full_until: the whole price up to the day full_to_day, then only the days that are left. by_days: always only the days that are left.
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS bill_mode text NOT NULL DEFAULT 'full' CHECK (bill_mode IN ('full', 'full_until', 'by_days')),
  ADD COLUMN IF NOT EXISTS full_to_day int NOT NULL DEFAULT 10 CHECK (full_to_day BETWEEN 1 AND 28),
  ADD COLUMN IF NOT EXISTS speed_percent int NOT NULL DEFAULT 100 CHECK (speed_percent BETWEEN 5 AND 500);   -- the speed control changes this one, so the normal speed is never lost
-- A rule can also be a multiple of the normal speed, such as 2 or 3 times.
ALTER TABLE profile_rules ADD COLUMN IF NOT EXISTS times numeric(4,2) NOT NULL DEFAULT 0 CHECK (times BETWEEN 0 AND 20), DROP CONSTRAINT IF EXISTS profile_rules_check, DROP CONSTRAINT IF EXISTS profile_rules_speed;
ALTER TABLE profile_rules ADD CONSTRAINT profile_rules_speed CHECK (target <> 'speed' OR times > 0 OR down_kbps > 0 AND up_kbps > 0);
INSERT INTO settings VALUES ('expired_profile', '') ON CONFLICT DO NOTHING;   -- the profile that everyone moves to at the end, unless their own profile says something else

-- A cashier has a balance too, but no users of their own.
ALTER TABLE roles DROP CONSTRAINT IF EXISTS roles_kind_check; ALTER TABLE roles ADD CONSTRAINT roles_kind_check CHECK (kind IN ('manager', 'staff', 'cashier'));
ALTER TABLE panel_users DROP CONSTRAINT IF EXISTS panel_users_role_check;
ALTER TABLE panel_users ADD CONSTRAINT panel_users_role_check CHECK (role IN ('admin', 'manager', 'staff', 'cashier')),
  ADD COLUMN IF NOT EXISTS profile_ids int[];   -- the only profiles this person may give to users. Empty (NULL): every profile that the one above them may
WITH once AS (UPDATE settings SET value = '7' WHERE key = 'roles_version' AND value = '6' RETURNING 1),
  r AS (UPDATE roles SET perms = perms || CASE key WHEN 'manager' THEN '{users.rename,users.delete,managers.edit,managers.transfer,profiles.prices}'::text[] ELSE '{}' END, kind = CASE key WHEN 'cashier' THEN 'cashier' ELSE kind END WHERE key IS NOT NULL AND EXISTS (SELECT 1 FROM once)),
  m AS (UPDATE customers SET mac_lock = NULL WHERE mac_lock IS NOT NULL AND EXISTS (SELECT 1 FROM once)),   -- the device lock is gone, so nobody may stay locked by it
  -- A manager may only sell what the one above them may, so those above keep what their people already sell.
  a AS (WITH RECURSIVE up AS (SELECT p.id AS profile, u.parent_id AS id FROM profiles p JOIN panel_users u ON u.id = ANY(p.allowed_managers) UNION SELECT up.profile, u.parent_id FROM up JOIN panel_users u ON u.id = up.id)
    UPDATE profiles p SET allowed_managers = ARRAY(SELECT DISTINCT x FROM unnest(p.allowed_managers || ARRAY(SELECT up.id FROM up WHERE up.profile = p.id AND up.id IS NOT NULL)) x) WHERE p.is_private AND EXISTS (SELECT 1 FROM once))
UPDATE panel_users SET role = 'cashier' WHERE role = 'staff' AND role_id = (SELECT id FROM roles WHERE key = 'cashier') AND EXISTS (SELECT 1 FROM once);

-- Bank accounts that customers pay into.
CREATE TABLE IF NOT EXISTS accounts (id serial PRIMARY KEY, name text NOT NULL UNIQUE CHECK (name <> ''), holder text, number text, enabled boolean NOT NULL DEFAULT true);
-- The speed of each connection between two reports of the router, for the live graph. Kept for two days.
CREATE TABLE IF NOT EXISTS speed_samples (username text NOT NULL, at timestamptz NOT NULL DEFAULT now(), secs real NOT NULL, down_bytes bigint NOT NULL, up_bytes bigint NOT NULL);
CREATE INDEX IF NOT EXISTS speed_samples_user ON speed_samples (username, at); CREATE INDEX IF NOT EXISTS speed_samples_at ON speed_samples (at);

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
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS account_id int REFERENCES accounts, ADD COLUMN IF NOT EXISTS reference text,   -- the bank account the money went to, and the number of the transfer
  ADD COLUMN IF NOT EXISTS checked_at timestamptz, ADD COLUMN IF NOT EXISTS checked_by text,                                  -- someone saw this money in the bank
  ADD COLUMN IF NOT EXISTS promise date, ADD COLUMN IF NOT EXISTS promise_note text;                                          -- when the customer said they will pay, and a private note
-- payer_id: whose balance was charged "cost". Empty: nobody's.
ALTER TABLE activations ADD COLUMN IF NOT EXISTS payer_id int REFERENCES panel_users, ADD COLUMN IF NOT EXISTS times int NOT NULL DEFAULT 1, ADD COLUMN IF NOT EXISTS given_back numeric(12,2) NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS part_refunded_at timestamptz;
UPDATE activations SET payer_id = manager_id WHERE payer_id IS NULL AND manager_id IS NOT NULL AND cost > 0;
-- Who keeps how much of each renewal. An empty manager is the main office. moved: it was added to their balance.
CREATE TABLE IF NOT EXISTS shares (activation_id int NOT NULL REFERENCES activations, manager_id int REFERENCES panel_users, keep numeric(12,2) NOT NULL, moved boolean NOT NULL DEFAULT false, UNIQUE NULLS NOT DISTINCT (activation_id, manager_id));
CREATE INDEX IF NOT EXISTS shares_manager ON shares (manager_id);
WITH old AS (SELECT * FROM activations a WHERE NOT EXISTS (SELECT 1 FROM shares s WHERE s.activation_id = a.id))
INSERT INTO shares SELECT id, NULL::int, CASE WHEN manager_id IS NULL THEN user_price ELSE cost END, false FROM old UNION ALL SELECT id, manager_id, user_price - cost, false FROM old WHERE manager_id IS NOT NULL;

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

CREATE OR REPLACE FUNCTION pool_of(p profiles) RETURNS text LANGUAGE sql IMMUTABLE AS $$ SELECT CASE WHEN p.pool_mode = 'server' THEN 'server:' ELSE '' END || nullif(p.pool, '') $$;

-- A free address from one of our own groups. People keep the one they had when it is still free.
CREATE OR REPLACE FUNCTION lease(p_pool text, p_username text) RETURNS inet LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE g ip_pools; got inet;
BEGIN
  SELECT * INTO g FROM ip_pools WHERE name = p_pool; IF NOT FOUND THEN RETURN NULL; END IF;
  PERFORM pg_advisory_xact_lock(7719);
  SELECT a.ip INTO got FROM (SELECT g.first_ip + s AS ip FROM generate_series(0, g.last_ip - g.first_ip) s) a LEFT JOIN ip_leases l ON l.ip = a.ip
    WHERE NOT EXISTS (SELECT 1 FROM sessions o WHERE o.stopped_at IS NULL AND o.ip = a.ip) AND NOT EXISTS (SELECT 1 FROM customers c WHERE c.static_ip = a.ip)
      AND (l.ip IS NULL OR l.at < now() - CASE WHEN l.username = p_username THEN interval '15 seconds' ELSE interval '10 minutes' END)
    ORDER BY (l.username = p_username) DESC NULLS LAST, l.at NULLS FIRST, a.ip LIMIT 1;
  IF got IS NOT NULL THEN INSERT INTO ip_leases VALUES (got, p_username, now()) ON CONFLICT (ip) DO UPDATE SET username = excluded.username, at = excluded.at; END IF;
  RETURN got;
END $$;

-- What a manager pays for a profile, and what their customer pays, both before tax. An empty manager is the main office.
-- Their own price is final. A price from above, or the normal one, gets their discount.
CREATE OR REPLACE FUNCTION list_price(p_manager int, p_profile int, OUT price numeric, OUT user_price numeric) LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  WITH RECURSIVE up AS (SELECT id, parent_id, discount_rate, 0 AS d FROM panel_users WHERE id = p_manager UNION ALL SELECT u.id, u.parent_id, u.discount_rate, up.d + 1 FROM panel_users u JOIN up ON u.id = up.parent_id WHERE up.d < 50),
    l AS (SELECT m.price, m.user_price, CASE WHEN m.manager_id IS NULL THEN 99 ELSE up.d END AS d FROM manager_prices m LEFT JOIN up ON up.id = m.manager_id WHERE m.profile_id = p_profile AND (m.manager_id IS NULL OR up.id IS NOT NULL)),
    base AS (SELECT coalesce((SELECT l.price FROM l WHERE l.price IS NOT NULL ORDER BY d LIMIT 1), p.price) AS b, coalesce((SELECT l.user_price FROM l WHERE l.user_price IS NOT NULL ORDER BY d LIMIT 1), p.price) AS u,
      EXISTS (SELECT 1 FROM l WHERE d = 0 AND l.price IS NOT NULL) AS own FROM profiles p WHERE p.id = p_profile)
  SELECT CASE WHEN own THEN b ELSE b - round(b * coalesce((SELECT discount_rate FROM up WHERE d = 0), 0) / 100, 2) END, u FROM base $$;

-- May this person give this profile to a user? Everyone above them must be allowed to as well. The main office may give every profile.
CREATE OR REPLACE FUNCTION may_sell(p_account int, p_profile int) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  WITH RECURSIVE up AS (SELECT id, parent_id, role, profile_ids, 0 AS d FROM panel_users WHERE id = p_account UNION ALL SELECT u.id, u.parent_id, u.role, u.profile_ids, up.d + 1 FROM panel_users u JOIN up ON u.id = up.parent_id WHERE up.d < 50)
  SELECT coalesce(bool_and((up.profile_ids IS NULL OR p.id = ANY(up.profile_ids)) AND (up.role <> 'manager' OR NOT p.is_private OR up.id = ANY(p.allowed_managers))), true) FROM up, profiles p WHERE p.id = p_profile $$;

-- A new username everywhere at once, so the use, connections and history stay with the person.
CREATE OR REPLACE FUNCTION rename_customer(p_id int, p_new text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old text;
BEGIN
  SELECT username INTO old FROM customers WHERE id = p_id FOR UPDATE;
  UPDATE customers SET username = p_new WHERE id = p_id;
  DELETE FROM usage_daily WHERE username = p_new;   -- left behind by a name that nobody had
  UPDATE usage_daily SET username = p_new WHERE username = old;
  UPDATE sessions SET login = coalesce(login, username), username = p_new WHERE username = old;
  UPDATE auth_log SET username = p_new WHERE username = old; UPDATE speed_samples SET username = p_new WHERE username = old;
  UPDATE ip_leases SET username = p_new WHERE username = old;
END $$;
CREATE OR REPLACE FUNCTION rename_account(p_id int, p_new text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old text;
BEGIN
  SELECT username INTO old FROM panel_users WHERE id = p_id FOR UPDATE;
  UPDATE panel_users SET username = p_new WHERE id = p_id;
  UPDATE panel_users SET created_by = p_new WHERE created_by = old; UPDATE customers SET created_by = p_new WHERE created_by = old;
  UPDATE panel_log SET who = p_new WHERE who = old; UPDATE journal SET who = p_new WHERE who = old;
  UPDATE invoices SET created_by = p_new WHERE created_by = old; UPDATE invoices SET paid_by = p_new WHERE paid_by = old; UPDATE invoices SET checked_by = p_new WHERE checked_by = old;
  UPDATE activations SET created_by = p_new WHERE created_by = old; UPDATE extra_time SET who = p_new WHERE who = old;
  UPDATE tickets SET created_by = p_new WHERE created_by = old; UPDATE ticket_notes SET who = p_new WHERE who = old;
END $$;
-- Removes a deleted user for ever. Only for users without bills or renewals; the database refuses the others.
CREATE OR REPLACE FUNCTION erase_customer(p_id int) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old text;
BEGIN
  DELETE FROM customers WHERE id = p_id AND deleted_at IS NOT NULL RETURNING username INTO old;
  DELETE FROM usage_daily WHERE username = old; DELETE FROM sessions WHERE username = old; DELETE FROM auth_log WHERE username = old; DELETE FROM speed_samples WHERE username = old; DELETE FROM ip_leases WHERE username = old;
END $$;

-- A profile with the speed control worked in. At 100 percent nothing changes.
CREATE OR REPLACE FUNCTION tuned(p profiles) RETURNS profiles LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  IF p.speed_percent <> 100 THEN
    p.down_kbps := greatest(p.down_kbps::bigint * p.speed_percent / 100, 1); p.up_kbps := greatest(p.up_kbps::bigint * p.speed_percent / 100, 1); p.burst := tuned_burst(p.burst, p.speed_percent / 100.0);
    p.slow_down_kbps := p.slow_down_kbps::bigint * p.speed_percent / 100; p.slow_up_kbps := p.slow_up_kbps::bigint * p.speed_percent / 100;
  END IF;
  RETURN p;
END $$;
CREATE OR REPLACE FUNCTION tuned_burst(b int[], x numeric) RETURNS int[] LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN cardinality(b) = 6 THEN ARRAY[greatest(b[1] * x, 1)::int, greatest(b[2] * x, 1)::int, greatest(b[3] * x, 1)::int, greatest(b[4] * x, 1)::int, b[5], b[6]] ELSE b END $$;

-- What a customer gets at this moment. The login, the router update and the panel all use this one answer.
-- mode: normal, slow (daily limit), rule:N, or ended (the profile is over but they may still connect). When allowed is false, mode says why.
CREATE OR REPLACE FUNCTION plan_now(p_username text, OUT allowed boolean, OUT mode text, OUT rate text, OUT pool text, OUT list text, OUT profile_id int, OUT left_secs bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE
  c customers; p profiles; n profiles; d usage_daily; r profile_rules; l_total bigint; l_secs bigint; over text; today bigint; next_id int; t time := localtime; dow int := extract(dow FROM now());
BEGIN
  SELECT * INTO c FROM customers WHERE username = p_username;
  IF NOT FOUND THEN allowed := false; mode := 'unknown username'; RETURN; END IF;
  SELECT * INTO p FROM profiles WHERE id = c.profile_id; p := tuned(p);
  profile_id := p.id; allowed := false;
  IF NOT c.enabled THEN mode := 'disabled'; RETURN; END IF;
  l_total := CASE WHEN c.trial AND p.free_bytes > 0 THEN p.free_bytes ELSE p.limit_total END;
  l_secs := CASE WHEN c.trial AND p.free_secs > 0 THEN p.free_secs ELSE p.limit_secs END;
  over := CASE WHEN c.expires_at + make_interval(days => p.grace_days) <= now() THEN 'expired'
    WHEN l_total > 0 AND c.used_down + c.used_up >= l_total + c.extra_bytes OR p.limit_down > 0 AND c.used_down >= p.limit_down + c.extra_bytes OR p.limit_up > 0 AND c.used_up >= p.limit_up + c.extra_bytes THEN 'data used up'
    WHEN l_secs > 0 AND c.used_secs >= l_secs THEN 'online time used up' END;
  IF over IS NOT NULL THEN
    IF over <> 'expired' AND p.quota_then = 'stop' THEN mode := over; RETURN; END IF;
    next_id := CASE WHEN over <> 'expired' AND p.quota_then = 'profile' THEN p.quota_next_profile_id ELSE coalesce(p.next_profile_id, (SELECT x.id FROM profiles x WHERE x.id::text = setting('expired_profile') AND x.id <> p.id AND coalesce(p.expired_pool, '') = '')) END;
    pool := coalesce(nullif(p.expired_pool, ''), nullif(setting('expired_pool'), ''));
    IF next_id IS NOT NULL THEN
      SELECT * INTO n FROM profiles WHERE id = next_id; n := tuned(n);
      profile_id := n.id; rate := speed_text(n.down_kbps, n.up_kbps, n.burst, n.priority); list := nullif(n.address_list, ''); pool := coalesce(nullif(p.expired_pool, ''), pool_of(n), pool);
    ELSIF pool IS NOT NULL THEN rate := setting('expired_rate');
    ELSE mode := over; RETURN; END IF;
    allowed := true; mode := 'ended'; RETURN;
  END IF;
  SELECT * INTO d FROM usage_daily WHERE username = c.username AND day = current_date;
  today := coalesce(d.down_bytes, 0) + coalesce(d.up_bytes, 0);
  pool := pool_of(p); list := nullif(p.address_list, ''); mode := 'normal'; rate := speed_text(p.down_kbps, p.up_kbps, p.burst, p.priority);
  IF p.daily_down > 0 AND d.down_bytes >= p.daily_down OR p.daily_up > 0 AND d.up_bytes >= p.daily_up OR p.daily_total > 0 AND today >= p.daily_total OR p.daily_secs > 0 AND d.seconds >= p.daily_secs THEN
    IF p.daily_then = 'profile' AND p.daily_next_profile_id IS NOT NULL THEN
      SELECT * INTO n FROM profiles WHERE id = p.daily_next_profile_id; n := tuned(n);
      profile_id := n.id; rate := speed_text(n.down_kbps, n.up_kbps, n.burst, n.priority); list := nullif(n.address_list, ''); pool := coalesce(pool_of(n), pool);
    ELSIF p.daily_then <> 'slow' OR p.slow_down_kbps = 0 OR p.slow_up_kbps = 0 THEN mode := 'daily limit reached'; RETURN;
    ELSE rate := speed_text(p.slow_down_kbps, p.slow_up_kbps, '{}', p.priority); END IF;
    mode := 'slow';
  ELSE
    SELECT * INTO r FROM profile_rules x WHERE x.profile_id = p.id AND today >= x.used_bytes AND CASE
        WHEN x.from_time = x.to_time THEN dow = ANY(x.days)
        WHEN x.from_time < x.to_time THEN dow = ANY(x.days) AND t >= x.from_time AND t < x.to_time
        ELSE dow = ANY(x.days) AND t >= x.from_time OR (dow + 6) % 7 = ANY(x.days) AND t < x.to_time END
      ORDER BY x.used_bytes DESC, x.id DESC LIMIT 1;
    IF FOUND THEN
      IF r.target = 'stop' THEN mode := 'stopped by a speed rule'; RETURN; END IF;
      mode := 'rule:' || r.id;
      IF r.target = 'speed' AND r.times > 0 THEN rate := speed_text((p.down_kbps * r.times)::int, (p.up_kbps * r.times)::int, tuned_burst(p.burst, r.times), p.priority);
      ELSIF r.target = 'speed' THEN rate := speed_text(greatest(r.down_kbps::bigint * p.speed_percent / 100, 1)::int, greatest(r.up_kbps::bigint * p.speed_percent / 100, 1)::int, tuned_burst(r.burst, p.speed_percent / 100.0), p.priority); ELSE pool := r.pool; END IF;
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

-- When a renewal of p_times periods would end, and which part of the first month is paid: days of of_days. Both are empty when the whole price counts.
-- The day of the renewal counts as a day. Someone who renews early starts on the day after their old end.
CREATE OR REPLACE FUNCTION period_bill(p profiles, p_old timestamptz, p_grace int, p_times int, OUT until timestamptz, OUT days int, OUT of_days int) LANGUAGE plpgsql STABLE AS $$
DECLARE kept boolean; d date; n date; prev date;
BEGIN
  p.period_amount := p.period_amount * p_times;
  until := period_end(p, p_old, p_grace);
  IF p.bill_mode = 'full' OR NOT p.limit_time OR p.month_day = 0 THEN RETURN; END IF;
  kept := coalesce(p_old + make_interval(days => p_grace) > now(), false);
  d := CASE WHEN kept THEN p_old::date ELSE current_date END;
  n := (date_trunc('month', d) + make_interval(days => p.month_day - 1))::date; IF d >= n THEN n := (n + interval '1 month')::date; END IF;
  prev := (n - interval '1 month')::date; of_days := n - prev;
  days := least(n - d + CASE WHEN kept OR p.end_time < time '12:00' THEN 0 ELSE 1 END, of_days);
  IF p.bill_mode = 'full_until' AND d <= prev + (p.full_to_day - p.month_day) THEN days := of_days; END IF;
  until := n + coalesce(p.end_time, time '23:59:59') + make_interval(months => p_times - 1);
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
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
  WITH y AS MATERIALIZED (SELECT n.*, CASE WHEN n.mode = 'ended' OR p.ignore_static_ip THEN NULL ELSE c.static_ip END AS fixed_ip, p.qos_in, p.qos_out FROM plan_now(p_username) n JOIN customers c ON c.username = p_username JOIN profiles p ON p.id = n.profile_id WHERE n.allowed),
    x AS MATERIALIZED (SELECT y.*, CASE WHEN fixed_ip IS NULL AND pool LIKE 'server:%' THEN lease(substr(pool, 8), p_username) ELSE fixed_ip END AS ip FROM y)
  SELECT 'Mikrotik-Rate-Limit', rate, ':=' FROM x
  UNION ALL SELECT 'Acct-Interim-Interval', setting('interim_seconds'), ':=' FROM x
  UNION ALL SELECT 'Session-Timeout', least(greatest(left_secs, 1), 2000000000)::text, ':=' FROM x WHERE left_secs IS NOT NULL
  UNION ALL SELECT 'Framed-IP-Address', host(ip), ':=' FROM x WHERE ip IS NOT NULL
  UNION ALL SELECT 'Framed-Pool', pool, ':=' FROM x WHERE pool NOT LIKE 'server:%' AND ip IS NULL
  UNION ALL SELECT 'Mikrotik-Address-List', list, ':=' FROM x WHERE list IS NOT NULL
  UNION ALL SELECT 'Cisco-AVPair', 'ip:sub-qos-policy-in=' || qos_in, '+=' FROM x WHERE qos_in <> ''
  UNION ALL SELECT 'Cisco-AVPair', 'ip:sub-qos-policy-out=' || qos_out, '+=' FROM x WHERE qos_out <> ''
  UNION ALL (SELECT a.attribute, a.value, '+=' FROM x JOIN profile_attributes a ON a.profile_id = x.profile_id WHERE a.enabled ORDER BY a.id) $$;
CREATE OR REPLACE VIEW radreply AS SELECT c.id, c.username, r.attribute, r.value, r.op FROM customers c CROSS JOIN LATERAL reply_lines(c.username) r;

-- Adds up what each customer used since the last renewal. It works from the running totals that accounting() keeps, so nothing is counted twice.
CREATE OR REPLACE FUNCTION count_use() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  UPDATE customers SET used_down = used_down + NEW.down_bytes - OLD.down_bytes, used_up = used_up + NEW.up_bytes - OLD.up_bytes, used_secs = used_secs + NEW.seconds - OLD.seconds WHERE username = NEW.username;
  IF NEW.updated_at > OLD.updated_at + interval '1 second' THEN
    INSERT INTO speed_samples VALUES (NEW.username, now(), extract(epoch FROM NEW.updated_at - OLD.updated_at), NEW.down_bytes - OLD.down_bytes, NEW.up_bytes - OLD.up_bytes);
  END IF;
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
  u := s.username;   -- it can differ from the login name after a user got a new username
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

-- WhatsApp. One row with the settings. min_secs and max_secs: how long a number waits after each reminder, picked by chance. per_day: the most reminders one number sends in a day.
-- testing: only the numbers in test_phones get messages, so everything can be tried before real customers are written to. manager_phone: users are told to call their own manager.
-- paid_shown: shows the tick for managers who want the paid WhatsApp of Meta. That is for later: nothing is sent or charged by it.
CREATE TABLE IF NOT EXISTS whatsapp (
  one boolean PRIMARY KEY DEFAULT true CHECK (one), enabled boolean NOT NULL DEFAULT false, contact text, days int[] NOT NULL DEFAULT '{3}', on_renew boolean NOT NULL DEFAULT true, commands boolean NOT NULL DEFAULT true,
  from_hour int NOT NULL DEFAULT 8 CHECK (from_hour BETWEEN 0 AND 23), to_hour int NOT NULL DEFAULT 24 CHECK (to_hour BETWEEN 1 AND 24), CHECK (from_hour < to_hour), min_secs int NOT NULL DEFAULT 30 CHECK (min_secs >= 0), max_secs int NOT NULL DEFAULT 1800, CHECK (min_secs <= max_secs), per_day int NOT NULL DEFAULT 400 CHECK (per_day > 0), logo boolean NOT NULL DEFAULT true, manager_phone boolean NOT NULL DEFAULT false, testing boolean NOT NULL DEFAULT true, test_phones text[] NOT NULL DEFAULT '{}', paid_shown boolean NOT NULL DEFAULT false, seen_at timestamptz, error text);
INSERT INTO whatsapp DEFAULT VALUES ON CONFLICT DO NOTHING;
-- The linked numbers. Each belongs to a manager, or to an admin for the main office. new: a code is wanted. code: the code is on screen. on: connected. off: connection lost, it comes back by itself. gone: it must be linked again.
CREATE TABLE IF NOT EXISTS wa_numbers (id serial PRIMARY KEY, account_id int NOT NULL REFERENCES panel_users ON DELETE CASCADE, status text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'code', 'on', 'off', 'gone')), by_phone text, qr text, letters text, phone text, name text, error text,
  linked_at timestamptz, slow_at timestamptz NOT NULL DEFAULT now(), quick_at timestamptz NOT NULL DEFAULT now(), limit_until timestamptz, created_at timestamptz NOT NULL DEFAULT now());
CREATE UNIQUE INDEX IF NOT EXISTS wa_numbers_phone ON wa_numbers (phone);
-- The texts for customers.
CREATE TABLE IF NOT EXISTS wa_texts (kind text PRIMARY KEY CHECK (kind IN ('soon', 'ended', 'renewed')), body text NOT NULL);
INSERT INTO wa_texts (kind, body) VALUES
  ('soon', '*Super Secure Network*

السلام علیکم {name}،
آپ کا انٹرنیٹ پیکج ({profile}) {date} کو ختم ہو رہا ہے۔ انٹرنیٹ چلتا رکھنے کے لیے اس سے پہلے ادائیگی کر کے اپنا پیکج ایکٹو کروا لیں۔

یہ ایک خودکار میسج ہے۔ کال یا میسج کے لیے یہ نمبر استعمال کریں: {number}

شکریہ، Super Secure Network'),
  ('ended', '*Super Secure Network*

السلام علیکم {name}،
آپ کا انٹرنیٹ پیکج ({profile}) {date} کو ختم ہو گیا ہے۔ انٹرنیٹ دوبارہ چلانے کے لیے ادائیگی کر کے اپنا پیکج ایکٹو کروا لیں۔

یہ ایک خودکار میسج ہے۔ کال یا میسج کے لیے یہ نمبر استعمال کریں: {number}

شکریہ، Super Secure Network'),
  ('renewed', '*Super Secure Network*

السلام علیکم {name}،
آپ کا انٹرنیٹ پیکج ({profile}) ایکٹو ہو گیا ہے۔ یہ {date} تک چلے گا۔

یہ ایک خودکار میسج ہے۔ کال یا میسج کے لیے یہ نمبر استعمال کریں: {number}

شکریہ، Super Secure Network') ON CONFLICT DO NOTHING;
-- Messages that go out. The key stops the same reminder from going twice.
CREATE TABLE IF NOT EXISTS wa_out (id bigserial PRIMARY KEY, key text NOT NULL UNIQUE, at timestamptz NOT NULL DEFAULT now(), customer_id int REFERENCES customers ON DELETE CASCADE, phone text NOT NULL, kind text NOT NULL CHECK (kind IN ('soon', 'ended', 'renewed', 'answer')),
  words jsonb NOT NULL DEFAULT '{}', status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sending', 'sent', 'delivered', 'read', 'failed')), next_try timestamptz NOT NULL DEFAULT now(), number_id int REFERENCES wa_numbers ON DELETE SET NULL, wa_id text, error text, who text);
CREATE INDEX IF NOT EXISTS wa_out_waiting ON wa_out (next_try) WHERE status = 'waiting'; CREATE INDEX IF NOT EXISTS wa_out_wa ON wa_out (wa_id); CREATE INDEX IF NOT EXISTS wa_out_customer ON wa_out (customer_id);
-- Commands that came in, and STOP or START from customers. Every other message is private and is not saved.
CREATE TABLE IF NOT EXISTS wa_in (id text PRIMARY KEY, at timestamptz NOT NULL, phone text NOT NULL, body text NOT NULL, who text, customer_id int REFERENCES customers ON DELETE CASCADE, answer text, saved_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS wa_in_at ON wa_in (at);
ALTER TABLE customers ADD COLUMN IF NOT EXISTS wa_off boolean NOT NULL DEFAULT false;   -- they asked for no messages
ALTER TABLE panel_users ADD COLUMN IF NOT EXISTS wa_paid boolean NOT NULL DEFAULT false;   -- this manager wants the paid WhatsApp, for later
ALTER TABLE panel_users ADD COLUMN IF NOT EXISTS whatsapp text UNIQUE;   -- the number this person sends commands from
-- 0300 1234567, +92 300 1234567 and 3001234567 all become 923001234567. NULL when it is not a mobile number. Two numbers in one box: the first counts.
CREATE OR REPLACE FUNCTION wa_number(p text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN d ~ '^923[0-9]{9}$' THEN d WHEN d ~ '^00923[0-9]{9}$' THEN substr(d, 3) WHEN d ~ '^9203[0-9]{9}$' THEN '92' || substr(d, 4) WHEN d ~ '^03[0-9]{9}$' THEN '92' || substr(d, 2) WHEN d ~ '^3[0-9]{9}$' THEN '92' || d WHEN t LIKE '+%' AND d !~ '^92' AND d ~ '^[1-9][0-9]{7,14}$' THEN d END
  FROM (SELECT btrim(split_part(translate(p, ',;/|' || chr(10), '/////'), '/', 1)) AS t) x CROSS JOIN LATERAL (SELECT regexp_replace(t, '[^0-9]', '', 'g') AS d) y $$;
-- Only customers of our own server get messages. For the others the end date here can be old, because the other system still renews them.
CREATE OR REPLACE FUNCTION wa_ours(c customers) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT c.deleted_at IS NULL AND (setting('moving') <> '1' OR c.moved_at IS NOT NULL OR EXISTS (SELECT 1 FROM sessions s WHERE s.username = c.username)) $$;
-- Which numbers write to the customers of a manager: that manager's own, or else those of the nearest one above, or else the main office's.
CREATE OR REPLACE FUNCTION wa_numbers_for(p_manager int) RETURNS int[] LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  WITH RECURSIVE up AS (SELECT id, parent_id, 0 AS d FROM panel_users WHERE id = p_manager UNION ALL SELECT u.id, u.parent_id, up.d + 1 FROM panel_users u JOIN up ON u.id = up.parent_id WHERE up.d < 50),
    n AS (SELECT w.id, coalesce(up.d, 99) AS d FROM wa_numbers w JOIN panel_users u ON u.id = w.account_id LEFT JOIN up ON up.id = u.id WHERE w.status IN ('on', 'off') AND (up.id IS NOT NULL OR u.role = 'admin'))
  SELECT coalesce(array_agg(id ORDER BY id), '{}') FROM n WHERE d = (SELECT min(d) FROM n) $$;
-- The number that users can call: the one in the settings. With manager_phone on, first the phone of their manager, or of the nearest manager above who has one.
CREATE OR REPLACE FUNCTION wa_contact(p_manager int) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  WITH RECURSIVE up AS (SELECT id, parent_id, phone, role, 0 AS d FROM panel_users WHERE id = p_manager UNION ALL SELECT u.id, u.parent_id, u.phone, u.role, up.d + 1 FROM panel_users u JOIN up ON u.id = up.parent_id WHERE up.d < 50)
  SELECT coalesce((SELECT btrim(phone) FROM up WHERE btrim(phone) <> '' AND (SELECT manager_phone FROM whatsapp) ORDER BY d LIMIT 1), (SELECT btrim(contact) FROM whatsapp), '') $$;
-- Puts one message in the queue. Says no (NULL) when WhatsApp is off, the number is missing, or this message was already made.
CREATE OR REPLACE FUNCTION wa_queue(p_customer int, p_kind text, p_key text, p_who text) RETURNS bigint LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  INSERT INTO wa_out (key, customer_id, phone, kind, words, who)
  SELECT p_key, c.id, wa_number(c.phone), p_kind, jsonb_build_object('name', coalesce(nullif(btrim(c.full_name), ''), c.username), 'username', c.username, 'profile', p.name, 'date', coalesce(to_char(c.expires_at, 'FMDD FMMonth YYYY'), 'no end date')), p_who
  FROM customers c JOIN profiles p ON p.id = c.profile_id CROSS JOIN whatsapp w
  WHERE c.id = p_customer AND w.enabled AND NOT c.wa_off AND wa_number(c.phone) IS NOT NULL AND CASE WHEN w.testing THEN c.deleted_at IS NULL AND wa_number(c.phone) = ANY(w.test_phones) ELSE wa_ours(c) END AND (p_kind <> 'renewed' OR w.on_renew AND c.enabled)
  ON CONFLICT (key) DO NOTHING RETURNING id $$;

-- Run every few minutes.
CREATE OR REPLACE FUNCTION maintain() RETURNS void LANGUAGE sql AS $$
  UPDATE sessions SET stopped_at = updated_at, cause = 'Lost' WHERE stopped_at IS NULL
    AND updated_at <= now() - make_interval(secs => 3 * setting('interim_seconds')::int + 60);
  DELETE FROM auth_log WHERE at < now() - interval '30 days';
  DELETE FROM speed_samples WHERE at < now() - interval '2 days';
  DELETE FROM wa_in WHERE at < now() - interval '180 days'; DELETE FROM wa_out WHERE at < now() - interval '180 days';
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
GRANT EXECUTE ON FUNCTION setting, plan_now, period_end TO srpanel;
GRANT DELETE ON profiles TO srpanel;
GRANT SELECT, INSERT, UPDATE, DELETE ON roles, profile_rules, profile_attributes TO srpanel;
GRANT SELECT ON session_given, ip_leases, backups TO srpanel;
GRANT SELECT, INSERT, UPDATE, DELETE ON sites, manager_prices, ip_pools TO srpanel;
GRANT DELETE ON panel_users TO srpanel;
GRANT SELECT, INSERT, UPDATE ON tickets TO srpanel;
GRANT SELECT, INSERT ON ticket_notes, extra_time TO srpanel;
GRANT EXECUTE ON FUNCTION list_price, rename_customer, rename_account, erase_customer TO srpanel;
GRANT EXECUTE ON FUNCTION may_sell, period_bill, tuned, tuned_burst TO srpanel;
GRANT SELECT, INSERT, UPDATE ON shares, accounts TO srpanel;
GRANT DELETE ON accounts TO srpanel;
GRANT SELECT ON speed_samples TO srpanel;
GRANT SELECT, UPDATE ON whatsapp, wa_texts TO srpanel;
GRANT SELECT, INSERT, UPDATE ON wa_out, wa_in TO srpanel;
GRANT SELECT, INSERT, UPDATE, DELETE ON wa_numbers TO srpanel;
GRANT EXECUTE ON FUNCTION wa_number, wa_ours, wa_numbers_for, wa_contact, wa_queue TO srpanel;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO srpanel;
