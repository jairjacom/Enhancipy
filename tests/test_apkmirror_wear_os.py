"""APKMirror's app_exists answer can be the Wear OS listing for a phone package."""
import unittest
from unittest import mock

from src.apkmirror import APKMirrorScraper


def _entry(pkg, name, link):
    return {"pname": pkg, "exists": True, "app": {"name": name, "link": link}}


class TestWearOsListing(unittest.TestCase):
    def test_wear_os_listing_is_dropped_so_the_phone_app_keeps_its_own_slug(self):
        payload = {"data": [
            _entry("com.google.android.apps.youtube.music", "YouTube Music (Wear OS)",
                   "/apk/google-inc/youtube-music-wear-os/"),
            _entry("com.google.android.youtube", "YouTube", "/apk/google-inc/youtube/"),
        ]}
        resp = mock.Mock(status_code=200)
        resp.json.return_value = payload
        with mock.patch("src.apkmirror.requests.post", return_value=resp):
            got = APKMirrorScraper().resolve_apps_info(
                ["com.google.android.apps.youtube.music", "com.google.android.youtube"]
            )
        self.assertNotIn("com.google.android.apps.youtube.music", got)
        self.assertEqual(got["com.google.android.youtube"]["apkmirrorAppName"], "youtube")


if __name__ == "__main__":
    unittest.main()
