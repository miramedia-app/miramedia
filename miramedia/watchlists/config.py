from typing import Annotated

from pydantic import AfterValidator

from miramedia.settings_base import SettingsSection

# Technical limits. They apply also when the configured limit is 0 or higher.
# A reorder request names each item, so a longer list could never be reordered.
HARD_MAX_LISTS_PER_USER = 500
HARD_MAX_ITEMS_PER_LIST = 10_000
# Together the two sides of the Upcoming window stay inside MAX_WINDOW_DAYS.
MAX_UPCOMING_DEFAULT_DAYS = 183


def _clamp(maximum: int) -> AfterValidator:
    """An old configuration can hold any number. Clamp it, so that startup still works."""
    return AfterValidator(lambda value: min(max(value, 0), maximum))


UpcomingDays = Annotated[int, _clamp(MAX_UPCOMING_DEFAULT_DAYS)]


class NativeWatchlistsConfig(SettingsSection):
    enabled: bool = True  # Master: sidebar + all native watchlist surfaces
    custom_lists: bool = True  # User-created private lists
    watch_next: bool = True  # Watch Next queue card / page
    watch_next_include_specials: bool = False
    upcoming: bool = True  # Upcoming schedule card / page
    upcoming_default_past_days: UpcomingDays = 0
    upcoming_default_future_days: UpcomingDays = 30


class WatchlistsConfig(SettingsSection):
    # Shared / cross-backend policies
    auto_remove_watched: bool = False
    # 0 = only the technical limit
    max_lists_per_user: Annotated[int, _clamp(HARD_MAX_LISTS_PER_USER)] = 0
    max_items_per_list: Annotated[int, _clamp(HARD_MAX_ITEMS_PER_LIST)] = 0

    native: NativeWatchlistsConfig = NativeWatchlistsConfig()

    @property
    def effective_max_lists_per_user(self) -> int:
        return self.max_lists_per_user or HARD_MAX_LISTS_PER_USER

    @property
    def effective_max_items_per_list(self) -> int:
        return self.max_items_per_list or HARD_MAX_ITEMS_PER_LIST

    @property
    def enabled(self) -> bool:
        """Derived: watchlists enabled if any backend is enabled."""
        return bool(self.native.enabled)

    @property
    def custom_lists_enabled(self) -> bool:
        return bool(self.native.enabled and self.native.custom_lists)

    @property
    def watch_next_enabled(self) -> bool:
        return bool(self.native.enabled and self.native.watch_next)

    @property
    def upcoming_enabled(self) -> bool:
        return bool(self.native.enabled and self.native.upcoming)
