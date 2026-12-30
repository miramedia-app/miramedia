from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from miramedia.indexers.sites.base import BaseSite

# Registry of all preloaded sites.
# Lazy imports to avoid import-time side effects.


def get_preloaded_sites() -> dict[str, type[BaseSite]]:
    from miramedia.indexers.sites.ext import ExtSite
    from miramedia.indexers.sites.eztv import EztvSite
    from miramedia.indexers.sites.internetarchive import InternetArchiveSite
    from miramedia.indexers.sites.knaben import KnabenSite
    from miramedia.indexers.sites.limetorrents import LimeTorrentsSite
    from miramedia.indexers.sites.nekobt import NekoBtSite
    from miramedia.indexers.sites.nyaa import NyaaSite
    from miramedia.indexers.sites.showrss import ShowRssSite
    from miramedia.indexers.sites.subsplease import SubsPleaseSite
    from miramedia.indexers.sites.thepiratebay import ThePirateBaySite
    from miramedia.indexers.sites.therarbg import TheRarbgSite
    from miramedia.indexers.sites.tokyotosho import TokyoToshoSite
    from miramedia.indexers.sites.torrentdownload import TorrentDownloadSite
    from miramedia.indexers.sites.torrentdownloads import TorrentDownloadsSite
    from miramedia.indexers.sites.torrentscsv import TorrentsCsvSite
    from miramedia.indexers.sites.uindex import UindexSite
    from miramedia.indexers.sites.x1337 import X1337Site
    from miramedia.indexers.sites.yts import YtsSite

    return {
        "yts": YtsSite,
        "eztv": EztvSite,
        "ext": ExtSite,
        "thepiratebay": ThePirateBaySite,
        "1337x": X1337Site,
        "limetorrents": LimeTorrentsSite,
        "nyaa": NyaaSite,
        "torrentdownloads": TorrentDownloadsSite,
        "knaben": KnabenSite,
        "torrentscsv": TorrentsCsvSite,
        "uindex": UindexSite,
        "torrentdownload": TorrentDownloadSite,
        "showrss": ShowRssSite,
        "tokyotosho": TokyoToshoSite,
        "nekobt": NekoBtSite,
        "subsplease": SubsPleaseSite,
        "therarbg": TheRarbgSite,
        "internetarchive": InternetArchiveSite,
    }


def get_candidate_sites() -> dict[str, type[BaseSite]]:
    """Replay only. Candidates never participate in seeding, search or polling."""
    from miramedia.indexers.sites.animetosho import AnimeToshoSite
    from miramedia.indexers.sites.bangumi import BangumiSite
    from miramedia.indexers.sites.bitsearch import BitSearchSite

    return {
        "animetosho": AnimeToshoSite,
        "bangumi": BangumiSite,
        "bitsearch": BitSearchSite,
    }
