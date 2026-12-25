from pydantic_settings import BaseSettings, PydanticBaseSettingsSource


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
