# Privacy policy

_Last updated: 4 December 2026_

OW AutoEditor is a desktop app that runs entirely on your own Windows PC. This policy explains what it does with your data.

## What the app accesses

- **Your video recordings**, in the folders you choose. They are read and edited on your PC only.
- **Your YouTube account**, only if you press **Connect YouTube**. The app asks Google for one permission, `youtube.upload`, which lets it upload videos and set their thumbnails on your channel. It cannot read, change or delete anything else in your Google account.

## Where your data goes

- **Nothing is sent to the developer.** The app has no servers, analytics, tracking or advertising.
- **Videos you approve** are uploaded directly from your PC to your own YouTube channel through Google's YouTube Data API.
- **Your Google sign-in** is saved on your PC, in the app's `secrets` folder. It is never sent anywhere except to Google.
- **Optional AI titles:** if you turn on Claude titles and add your own API key, a few frames and the detected events of a clip are sent to Anthropic's API to write the title. This is off by default.

## Your control

- Disconnect at any time by deleting the app's `secrets\youtube_token.json`, or by removing the app's access in your Google account at <https://myaccount.google.com/permissions>.
- Deleting the app folder removes everything it stored.

The app's use of information received from Google APIs follows the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. Uploads use the [YouTube API Services](https://developers.google.com/youtube/terms/api-services-terms-of-service); see also the [Google Privacy Policy](https://policies.google.com/privacy).

## Contact

Questions: open an issue on this project's GitHub page.
