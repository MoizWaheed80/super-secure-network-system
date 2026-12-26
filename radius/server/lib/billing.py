"""Every money rule in one place. Amounts are exact decimals, rounded to two places once per line."""
import json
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


def quote(db, customers, profile_id=None):
    """What each customer's renewal costs. customers are locked rows from the caller."""
    out = []
    for c in customers:
        p = rows(db, 'SELECT * FROM profiles WHERE id = %s', (profile_id or c['profile_id'],))
        if not p:
            raise Refused('This plan was deleted. Reload the page.')
        p = p[0]
        m = rows(db, 'SELECT id, username, role, discount_rate, balance, enabled FROM panel_users WHERE id = %s', (c['manager_id'],)) if c['manager_id'] else []
        charged = m[0] if m and m[0]['role'] == 'manager' else None
        db.execute(f"SELECT coalesce(%s, now()) > now() AS running, greatest(coalesce(%s, now()), now()) + make_interval({p['period_unit']} => %s) AS until", (c['expires_at'], c['expires_at'], p['period_amount']))
        t = db.fetchone()
        if c['expires_at'] is None:
            raise Refused(f"{c['username']} never expires, so there is nothing to renew.")
        if t['running'] and p['id'] != c['profile_id']:
            raise Refused(f"{c['username']} still has time left on another profile. Change the profile when that ends, or an admin can change it on the Edit tab.")
        out.append({'customer': c, 'profile': p, 'manager': charged, 'until': t['until'], **price(p, charged['discount_rate'] if charged else 0)})
    return out


def activate(db, customers, profile_id, paid, method, key, who):
    """Renews customers. Either all of them are renewed and charged, or none."""
    if paid and method not in METHODS:
        raise Refused('Choose how the customer paid.')
    if rows(db, 'SELECT 1 FROM activations WHERE request_key = %s LIMIT 1', (key,)):
        return []   # the same request arrived twice, for example after a lost connection
    lines = quote(db, customers, profile_id)
    for m in sorted({q['manager']['id'] for q in lines if q['manager']}):
        db.execute('SELECT 1 FROM panel_users WHERE id = %s FOR UPDATE', (m,))
    for q in lines:
        c, p = q['customer'], q['profile']
        if q['manager'] and q['cost']:
            move(db, q['manager']['id'], 'Renewal', -q['cost'], who, f"{c['username']}, {p['name']}")
        i = add_invoice(db, c, [{'item': p['name'], 'qty': 1, 'price': str(money(p['price']))}], 0, p['vat'], who, paid, method)
        db.execute('INSERT INTO activations (customer_id, manager_id, profile_id, user_price, cost, old_expires_at, new_expires_at, invoice_id, created_by, request_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                   (c['id'], q['manager'] and q['manager']['id'], p['id'], q['user'], q['cost'], c['expires_at'], q['until'], i, who, key))
        db.execute('UPDATE customers SET expires_at = %s, profile_id = %s WHERE id = %s', (q['until'], p['id'], c['id']))
    return lines


def refund(db, activation_id, who):
    """Undoes the latest renewal of a customer: the time, the manager's charge and the invoice."""
    a = rows(db, 'SELECT a.*, c.username FROM activations a JOIN customers c ON c.id = a.customer_id WHERE a.id = %s FOR UPDATE OF a, c', (activation_id,))
    if not a:
        raise Refused('This renewal does not exist.')
    a = a[0]
    if a['refunded_at']:
        raise Refused('The money for this renewal was already given back.')
    if rows(db, 'SELECT 1 FROM activations WHERE customer_id = %s AND id > %s AND refunded_at IS NULL', (a['customer_id'], a['id'])):
        raise Refused('This customer has a newer renewal. Give the money back for that one first.')
    now = rows(db, 'SELECT expires_at = %s AS same FROM customers WHERE id = %s', (a['new_expires_at'], a['customer_id']))[0]
    if not now['same']:
        raise Refused('The end date was changed after this renewal, so it cannot be undone here. Change the date and the balance by hand.')
    if a['manager_id'] and a['cost']:
        move(db, a['manager_id'], 'Refund', a['cost'], who, a['username'])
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
    db.execute('''INSERT INTO invoices (customer_id, manager_id, created_by, items, subtotal, discount, vat, total, due, paid_at, method, note)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END, %s, %s) RETURNING id''',
               (customer['id'], customer['manager_id'], who, Json(items, dumps=json.dumps), subtotal, discount, vat, subtotal - discount + vat, due, paid, method if paid else None, note))
    return db.fetchone()['id']
