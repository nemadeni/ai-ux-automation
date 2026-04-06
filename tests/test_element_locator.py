"""Tests for the element locator module."""

from unittest.mock import MagicMock

import pytest

from idrac_automation.browser.element_locator import ElementLocator


class TestElementLocator:
    """Tests for ElementLocator."""

    def _make_mock_driver(self):
        """Create a mock BrowserDriver with a Playwright Page mock."""
        driver = MagicMock()
        mock_page = MagicMock()
        # Default: locator().count() returns 1 (found), .first returns a Locator
        mock_locator = MagicMock()
        mock_locator.count.return_value = 1
        mock_locator.first = MagicMock()
        mock_page.locator.return_value = mock_locator
        mock_page.get_by_role.return_value = mock_locator
        driver.page = mock_page
        return driver

    def test_find_by_multiple_strategies_by_id(self):
        driver = self._make_mock_driver()
        locator = ElementLocator(driver)
        descriptor = {"id": "btnLogin", "css": "#btnLogin", "xpath": "//button[@id='btnLogin']"}

        result = locator.find_by_multiple_strategies(descriptor)
        assert result is not None
        # ID strategy tried first — page.locator("#btnLogin")
        driver.page.locator.assert_called()

    def test_find_by_multiple_strategies_fallback(self):
        driver = self._make_mock_driver()
        call_count = [0]

        def _locator_side_effect(selector):
            call_count[0] += 1
            loc = MagicMock()
            if call_count[0] <= 1:
                # First strategy (id) fails
                loc.count.return_value = 0
            else:
                # Second strategy (css) succeeds
                loc.count.return_value = 1
                loc.first = MagicMock()
            return loc

        driver.page.locator.side_effect = _locator_side_effect

        locator = ElementLocator(driver)
        descriptor = {"id": "missing", "css": "#found", "xpath": "//div"}

        result = locator.find_by_multiple_strategies(descriptor)
        assert result is not None

    def test_find_by_multiple_strategies_all_fail(self):
        driver = self._make_mock_driver()
        # All locators report count=0
        fail_locator = MagicMock()
        fail_locator.count.return_value = 0
        driver.page.locator.return_value = fail_locator
        driver.page.get_by_role.return_value = fail_locator

        locator = ElementLocator(driver)
        descriptor = {"id": "nope", "css": "#nope"}

        with pytest.raises(Exception):
            locator.find_by_multiple_strategies(descriptor)


class TestDescriptorHandling:
    """Tests for descriptor parsing and handling."""

    def test_empty_descriptor(self):
        driver = MagicMock()
        mock_page = MagicMock()
        fail_loc = MagicMock()
        fail_loc.count.return_value = 0
        mock_page.locator.return_value = fail_loc
        mock_page.get_by_role.return_value = fail_loc
        driver.page = mock_page
        locator = ElementLocator(driver)

        with pytest.raises(Exception):
            locator.find_by_multiple_strategies({})

    def test_descriptor_with_only_text(self):
        driver = MagicMock()
        mock_page = MagicMock()
        # link_text strategy uses get_by_role
        found_loc = MagicMock()
        found_loc.count.return_value = 1
        found_loc.first = MagicMock()
        mock_page.get_by_role.return_value = found_loc
        # text key is not a strategy — only link_text matters
        mock_page.locator.return_value = MagicMock(count=MagicMock(return_value=0))
        driver.page = mock_page

        locator = ElementLocator(driver)
        descriptor = {"text": "Submit", "link_text": "Submit"}

        result = locator.find_by_multiple_strategies(descriptor)
        assert result is not None
