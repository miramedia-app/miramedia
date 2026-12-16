"""Parse untrusted XML (indexer and feed responses) with the standard library.

ElementTree does not fetch external entities or DTDs: Expat itself opens no
files and no network connections. Expat 2.7.2+ also limits entity
amplification ("billion laughs", "quadratic blowup"), large tokens and dynamic
memory use (https://docs.python.org/3.13/library/xml.html#xml-security), so an
older Expat is refused instead of used.

Like defusedxml's default, documents that declare entities are rejected: no
feed we read needs them, and refusing them removes entity expansion entirely.
"""

import xml.etree.ElementTree as ET
from xml.parsers import expat

MIN_EXPAT_VERSION = (2, 7, 2)


class XmlEntitiesForbiddenError(ValueError):
    """The document declares an entity (internal, external or unparsed)."""


class UnsafeXmlParserError(RuntimeError):
    """The Expat library is too old to parse untrusted XML safely."""


def _forbid_entity(*_args: object) -> None:
    msg = "XML entity declarations are not allowed"
    raise XmlEntitiesForbiddenError(msg)


def fromstring(text: str | bytes) -> ET.Element:
    """Parse ``text`` like ``ElementTree.fromstring``, refusing entity declarations.

    Raises ``ET.ParseError`` for malformed XML, ``XmlEntitiesForbiddenError``
    when the document declares an entity, and ``UnsafeXmlParserError`` when
    the Expat library is older than ``MIN_EXPAT_VERSION``.
    """
    if expat.version_info < MIN_EXPAT_VERSION:
        msg = (
            f"Expat {expat.EXPAT_VERSION} is older than "
            f"{'.'.join(map(str, MIN_EXPAT_VERSION))}; refusing to parse untrusted XML"
        )
        raise UnsafeXmlParserError(msg)
    # A first pass without building a tree: Expat reports declarations before
    # anything uses them, so a forbidden entity stops the parse early.
    guard = expat.ParserCreate()
    guard.EntityDeclHandler = _forbid_entity
    guard.UnparsedEntityDeclHandler = _forbid_entity
    try:
        guard.Parse(text, True)
    except expat.ExpatError as exc:
        error = ET.ParseError(str(exc))
        error.code = exc.code
        error.position = (exc.lineno, exc.offset)
        raise error from exc
    return ET.fromstring(text)  # noqa: S314 - Expat version checked and entities refused above
