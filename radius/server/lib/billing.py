"""Every money rule in one place. Amounts are exact decimals, rounded to two places once per line."""
import datetime as dt, json
from decimal import ROUND_HALF_UP, Decimal
from psycopg2.extras import Json

METHODS = ('Cash', 'Bank', 'JazzCash', 'Easypaisa', 'Other')


class Refused(Exception):
    pass


def money(n):
    return Decimal(n).quantize(Decimal('0.01'), ROUND_HALF_UP)


def percent(amount, rate):
    return money(Decimal(amount) * Decimal(rate) / 100)


def pkr(n):
    return f'PKR {money(n):,.2f}'


def price(profile, discount_rate):
    """The user pays the price plus VAT. The manager is charged that, less their discount on the price."""
    vat = percent(profile['price'], profile['vat'])
    user = money(profile['price']) + vat
    return {'vat': vat, 'user': user, 'cost': user - percent(profile['price'], discount_rate)}


def rows(db, sql, args=()):
    db.execute(sql, args)
    return [dict(r) for r in db.fetchall()]


def move(db, manager_id, operation, amount, who, detail='', debt=0):
    """The only place a balance changes, so the journal always adds up to the balance."""
    m = rows(db, 'SELECT username, balance, debt FROM panel_users WHERE id = %s FOR UPDATE', (manager_id,))[0]
    balance, owed = m['balance'] + amount, m['debt'] + debt
    if balance < 0:
        raise Refused(f"{m['username']} has {pkr(m['balance'])}, and this needs {pkr(-amount)}. Nothing was changed.")
    if owed < 0:
        raise Refused(f"{m['username']} owes only {pkr(m['debt'])}. Nothing was changed.")
    db.execute('UPDATE panel_users SET balance = %s, debt = %s WHERE id = %s', (balance, owed, manager_id))
    db.execute('INSERT INTO journal (manager_id, operation, amount, balance, debt, detail, who) VALUES (%s,%s,%s,%s,%s,%s,%s)', (manager_id, operation, amount, balance, owed, detail[:500], who))


def quote(db, customers, profile_id=None, sell=None, points=False):
    """What each customer's renewal costs. customers are locked rows from the caller. sell is the price the customer pays, when the profile allows a higher one."""
    out, spent = [], {}
    for c in customers:
        p = rows(db, 'SELECT * FROM profiles WHERE id = %s', (profile_id or c['profile_id'],))
        if not p:
            raise Refused('This profile was deleted. Reload the page.')
        p = p[0]
        old = p if p['id'] == c['profile_id'] else rows(db, 'SELECT * FROM profiles WHERE id = %s', (c['profile_id'],))[0]
        m = rows(db, 'SELECT id, username, role, discount_rate, balance, debt, debt_limit, enabled FROM panel_users WHERE id = %s', (c['manager_id'],)) if c['manager_id'] else []
        charged = m[0] if m and m[0]['role'] == 'manager' else None
        check_sale(p, charged and charged['id'], charged and charged['username'])
        db.execute('SELECT mode, allowed FROM plan_now(%s)', (c['username'],))
        n = db.fetchone(); over = n['mode'] in ('ended', 'expired', 'data used up', 'online time used up')
        db.execute('SELECT coalesce(%s, now()) > now() AS running', (c['expires_at'],))
        running = db.fetchone()['running'] and not over
        if c['expires_at'] is None and not over and old['limit_time']:
            raise Refused(f"{c['username']} never expires, so there is nothing to renew.")
        if (running or c['expires_at'] is None and not over) and p['id'] != c['profile_id']:
            raise Refused(f"{c['username']} still has time left on another profile. Change the profile when that ends, or someone who may do so can change it on the Edit tab.")
        # Another profile starts now. The same profile keeps the time that is left.
        db.execute('SELECT period_end(p, %s, %s) AS until FROM profiles p WHERE p.id = %s', (c['expires_at'] if p is old else None, p['grace_days'], p['id']))
        until = db.fetchone()['until'] if c['expires_at'] or p is not old else None   # someone who never expires stays so
        cost = price(p, charged['discount_rate'] if charged else 0)
        cost['price'] = money(p['price'])
        if sell is not None:
            sell = money(sell)
            if sell != cost['price'] and not cost['price'] <= sell <= p['max_price']:
                raise Refused(f"{p['name']} can be sold for {pkr(p['price'])}" + (f" to {pkr(p['max_price'])}." if p['max_price'] > p['price'] else ' only.'))
            cost.update(price=sell, vat=percent(sell, p['vat'])); cost['user'] = sell + cost['vat']
        if points:
            if not p['points_price']:
                raise Refused(f"{p['name']} cannot be paid with points.")
            if c['points'] < p['points_price']:
                raise Refused(f"{c['username']} has {c['points']} points, and {p['name']} needs {p['points_price']}.")
            cost.update(vat=Decimal(0), user=Decimal(0))
        loan = Decimal(0)
        if charged:
            before = spent.setdefault(charged['id'], {'balance': charged['balance'], 'debt': charged['debt']})
            short = max(cost['cost'] - before['balance'], Decimal(0))
            if short and p['allow_loan'] and before['debt'] + short <= charged['debt_limit']:
                loan = short
            before['balance'] -= cost['cost'] - loan; before['debt'] += loan
        out.append({'customer': c, 'profile': p, 'old': old, 'manager': charged, 'until': until, 'loan': loan, **cost})
    return out


def check_sale(p, manager_id, name):
    """May this profile be given to a customer of this manager? The main office may sell every profile that is on."""
    if not p['enabled']:
        raise Refused(f"The profile {p['name']} is turned off. Choose another one.")
    if p['kind'] == 'Expired':
        raise Refused(f"{p['name']} is only for users whose own profile has ended. Choose another one.")
    if manager_id and p['allowed_managers'] and manager_id not in p['allowed_managers']:
        raise Refused(f"{name} may not sell the profile {p['name']}. Choose another one.")


def activate(db, customers, profile_id, paid, method, key, who, sell=None):
    """Renews customers. Either all of them are renewed and charged, or none."""
    points = method == 'Points'
    if points:
        paid = True
    if paid and method not in METHODS + ('Points',):
        raise Refused('Choose how the customer paid.')
    if rows(db, 'SELECT 1 FROM activations WHERE request_key = %s LIMIT 1', (key,)):
        return []   # the same request arrived twice, for example after a lost connection
    for m in sorted({c['manager_id'] for c in customers if c['manager_id']}):
        db.execute('SELECT 1 FROM panel_users WHERE id = %s FOR UPDATE', (m,))
    lines = quote(db, customers, profile_id, sell, points)
    for q in lines:
        c, p, old = q['customer'], q['profile'], q['old']
        if q['manager'] and q['cost']:
            move(db, q['manager']['id'], 'Renewal', q['loan'] - q['cost'], who, f"{c['username']}, {p['name']}" + (f", {pkr(q['loan'])} added to what they owe" if q['loan'] else ''), q['loan'])
        db.execute('SELECT current_date + %s AS day', (p['pay_days'],))   # the day in Pakistan, also when the computer runs on another time
        due = db.fetchone()['day'] if not paid and p['kind'] == 'Postpaid' else None
        i = add_invoice(db, c, [{'item': p['name'], 'qty': 1, 'price': str(q['price'])}], q['price'] if points else 0, p['vat'], who, paid, method, due)
        change = -p['points_price'] if points else p['points']
        # Unused data moves to the new period only when the profile says so.
        left = 0
        if old['carry'] and not c['trial']:
            used = {'limit_total': c['used_down'] + c['used_up'], 'limit_down': c['used_down'], 'limit_up': c['used_up']}
            left = next((max(old[k] + c['extra_bytes'] - n, 0) for k, n in used.items() if old[k]), 0)
        before = {k: c[k] for k in ('used_down', 'used_up', 'used_secs', 'extra_bytes', 'trial', 'profile_id')}
        db.execute('INSERT INTO activations (customer_id, manager_id, profile_id, user_price, cost, loan, points, before, old_expires_at, new_expires_at, invoice_id, created_by, request_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                   (c['id'], q['manager'] and q['manager']['id'], p['id'], q['user'], q['cost'], q['loan'], change, Json(before), c['expires_at'], q['until'], i, who, key))
        db.execute('UPDATE customers SET expires_at = %s, profile_id = %s, used_down = 0, used_up = 0, used_secs = 0, extra_bytes = %s, trial = false, points = points + %s WHERE id = %s', (q['until'], p['id'], left, change, c['id']))
    return lines


def refund(db, activation_id, who):
    """Undoes the latest renewal of a customer: the time, the data, the points, the manager's charge and the invoice."""
    a = rows(db, 'SELECT a.*, c.username, p.allow_refund, p.name AS profile FROM activations a JOIN customers c ON c.id = a.customer_id JOIN profiles p ON p.id = a.profile_id WHERE a.id = %s FOR UPDATE OF a, c', (activation_id,))
    if not a:
        raise Refused('This renewal does not exist.')
    a = a[0]
    if a['refunded_at']:
        raise Refused('The money for this renewal was already given back.')
    if not a['allow_refund']:
        raise Refused(f"The profile {a['profile']} does not allow giving money back. An admin can change that in the profile.")
    if rows(db, 'SELECT 1 FROM activations WHERE customer_id = %s AND id > %s AND refunded_at IS NULL', (a['customer_id'], a['id'])):
        raise Refused('This customer has a newer renewal. Give the money back for that one first.')
    now = rows(db, 'SELECT expires_at IS NOT DISTINCT FROM %s AND profile_id = %s AS same FROM customers WHERE id = %s', (a['new_expires_at'], a['profile_id'], a['customer_id']))[0]
    if not now['same']:
        raise Refused('The end date or the profile was changed after this renewal, so it cannot be undone here. Change the date and the balance by hand.')
    if a['manager_id'] and a['cost']:
        # What was lent comes off the debt first, unless they already paid it. The rest goes back to the balance.
        owed = rows(db, 'SELECT debt FROM panel_users WHERE id = %s FOR UPDATE', (a['manager_id'],))[0]['debt']
        off = min(a['loan'], owed)
        move(db, a['manager_id'], 'Refund', a['cost'] - off, who, a['username'], -off)
    b = a['before']
    if b:
        db.execute("UPDATE customers SET expires_at = %s, profile_id = %s, used_down = used_down + %s, used_up = used_up + %s, used_secs = used_secs + %s, extra_bytes = %s, trial = %s, points = greatest(points - %s, 0) WHERE id = %s",
                   (a['old_expires_at'], b['profile_id'], b['used_down'], b['used_up'], b['used_secs'], b['extra_bytes'], b['trial'], a['points'], a['customer_id']))
    else:   # a renewal from before profiles had limits
        db.execute('UPDATE customers SET expires_at = coalesce(%s, now()) WHERE id = %s', (a['old_expires_at'], a['customer_id']))
    db.execute('UPDATE activations SET refunded_at = now() WHERE id = %s', (a['id'],))
    db.execute('UPDATE invoices SET cancelled_at = now() WHERE id = %s', (a['invoice_id'],))
    return a['username']


def add_invoice(db, customer, items, discount, vat_rate, who, paid, method, due=None, note=None):
    subtotal = sum((money(Decimal(i['price']) * i['qty']) for i in items), Decimal(0))
    discount = money(discount)
    if discount > subtotal:
        raise Refused('The discount is larger than the bill. Write a smaller discount.')
    vat = percent(subtotal - discount, vat_rate)
    db.execute('''INSERT INTO invoices (customer_id, manager_id, created_by, items, subtotal, discount, vat, total, due, paid_at, paid_by, method, note)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END, %s, %s, %s) RETURNING id''',
               (customer['id'], customer['manager_id'], who, Json(items, dumps=json.dumps), subtotal, discount, vat, subtotal - discount + vat, due, paid, who if paid else None, method if paid else None, note))
    return db.fetchone()['id']
