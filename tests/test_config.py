"""Tests for configuration module."""




class TestConfig:
    """Tests for AppConfig loading."""

    def test_default_config_loads(self):
        """Config should load with defaults even without .env file."""
        # Clear any cached singleton
        import idrac_automation.config as cfg_module
        cfg_module._config_instance = None

        config = cfg_module.get_config()
        assert config is not None
        assert config.browser.type in ("chrome", "chromium", "firefox")

    def test_config_singleton(self):
        """get_config() should return the same instance."""
        import idrac_automation.config as cfg_module
        cfg_module._config_instance = None

        c1 = cfg_module.get_config()
        c2 = cfg_module.get_config()
        assert c1 is c2

    def test_browser_settings_defaults(self):
        import idrac_automation.config as cfg_module
        cfg_module._config_instance = None

        config = cfg_module.get_config()
        assert config.browser.headless is False or config.browser.headless is True
        assert config.browser.timeout > 0

    def test_logging_defaults(self):
        import idrac_automation.config as cfg_module
        cfg_module._config_instance = None

        config = cfg_module.get_config()
        assert config.logging.level.upper() in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class TestActionTypes:
    """Tests for configuration data types."""

    def test_window_size_tuple(self):
        import idrac_automation.config as cfg_module
        cfg_module._config_instance = None

        config = cfg_module.get_config()
        assert hasattr(config.browser, "window_size")
