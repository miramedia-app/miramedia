from typing import Annotated

from pydantic import AfterValidator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource


def limited(minimum: float, maximum: float | None = None) -> AfterValidator:
    """An old configuration can hold any number. Clamp it, so that startup still works."""

    def clamp[N: (int, float)](value: N) -> N:
        if value < minimum:
            return type(value)(minimum)
        if maximum is not None and value > maximum:
            return type(value)(maximum)
        return value

    return AfterValidator(clamp)


NotNegative = Annotated[int, limited(0)]
AtLeastOne = Annotated[int, limited(1)]
Port = Annotated[int, limited(1, 65535)]
Fraction = Annotated[float, limited(0, 1)]


class SettingsSection(BaseSettings):
    """Base of every configuration section below ``MiraMediaConfig``.

    A section takes its values only from its parent. ``MiraMediaConfig`` alone
    reads the environment, with the ``MIRAMEDIA_`` prefix.
    """

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],  # noqa: ARG003
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Without a prefix, an environment source would match names such as PATH or USER.
        return (init_settings,)
