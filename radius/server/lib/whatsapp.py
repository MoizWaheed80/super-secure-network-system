"""Two pieces of the WhatsApp part: filling in a text, and reading "amir active 3".
Sending, linking numbers and renewing by message are not here. Left out of the public copy on purpose. See server/README.md."""
import re

METHOD = {'cash': 'Cash', 'bank': 'Bank', 'jazzcash': 'JazzCash', 'easypaisa': 'Easypaisa'}
UNPAID, FILLER, ON = {'unpaid', 'later', 'udhar', 'udhaar'}, {'month', 'months', 'mahina', 'mahine', 'paid', 'please', 'for'}, {'active', 'activate', 'activ', 'aktive'}
MONTHS = dict(zip('January February March April May June July August September October November December'.split(), 'جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر'.split()))


def fill(body, words):
    """The text for one person. Without a number to call, the line about it is left out."""
    if not words.get('number'):
        body = '\n'.join(re.sub(r'[^.!?۔]*\{number\}[^.!?۔]*[.!?۔]?', '', x) if '{number}' in x else x for x in body.split('\n'))
        body = re.sub(r'\n{3,}', '\n\n', body)
    urdu = re.search('[\u0600-\u06ff]', body)
    if urdu:   # the month in Urdu, and an unseen mark around English words and numbers so that they keep their order
        words = {**words, 'date': re.sub(r'[A-Z][a-z]+', lambda m: MONTHS.get(m[0], m[0]), words.get('date') or '')}
        words = {k: f'\u200e{v}\u200e' if v and k != 'date' and not re.search('[\u0600-\u06ff]', str(v)) else v for k, v in words.items()}
    return re.sub(r'\{(\w+)\}', lambda m: re.sub(r'\s+', ' ', str(words.get(m[1], ''))).strip(), body).strip()


def understand(text):
    """'amir active 3 jazzcash' becomes its parts. None when it is not such a message, and {} when it looks like one but is not clear. These numbers are also used for normal talk, so most messages are none."""
    w = text.lower().replace(',', ' ').split()
    if len(w) < 2 or not (w[1] in ON or w[0] in ON):
        return None
    out = {'name': w[0] if w[1] in ON else w[1], 'months': None, 'method': 'Cash', 'paid': True, 'again': False}
    for x in w[2:]:
        n = re.fullmatch(r'(\d{1,3})(months?|m)?', x)
        if n and out['months'] is None:
            out['months'] = int(n[1])
        elif x in METHOD:
            out['method'] = METHOD[x]
        elif x in UNPAID:
            out['paid'] = False
        elif x == 'again':
            out['again'] = True
        elif x not in FILLER:
            return {} if len(w) <= 6 and out['months'] is not None else None
    return out


if __name__ == '__main__':
    raise SystemExit('The WhatsApp part is not complete in the public copy, so it cannot send or read messages.')
