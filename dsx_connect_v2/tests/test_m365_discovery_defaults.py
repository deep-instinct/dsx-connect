import pytest

from dsx_connect_v2.control_plane.discovery_transport import _default_asset_type_for_platform


@pytest.mark.parametrize("platform", ["sharepoint", "onedrive"])
def test_m365_discovery_defaults_to_folder(platform):
    assert _default_asset_type_for_platform(platform) == "folder"
