"""Text rules shared by server-side searches that must match browser behaviour."""

# ECMAScript WhiteSpace + LineTerminator code points stripped by
# ``String.prototype.trim``. Bare ``str.strip()`` differs: it keeps U+FEFF and
# strips U+001C through U+001F.
ECMA_TRIM_CHARS = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def ecma_trim(q: str | None) -> str | None:
    """``q`` trimmed like JavaScript's ``trim()``; ``None`` when nothing is left."""
    if q is None:
        return None
    return q.strip(ECMA_TRIM_CHARS) or None
