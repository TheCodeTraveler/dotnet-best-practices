# Fixture sources (android)

The sha256 is of the original file, before trimming.

| Fixture | Source | sha256 of the original | What was kept |
|---|---|---|---|
| `google_apis-sys-img2-4-2026-12-18.xml` | https://dl.google.com/android/repository/sys-img/google_apis/sys-img2-4.xml, fetched 2026-12-18 (the day Google added android-37.2;google_apis) | `d6040ec0c1f939ed757cef2cb199aacd594d178a37dbb4486ce84564060beccf` | x86_64 packages of Android 28 to 37.2 (both tags) plus the 37.2 beta3 preview, which include the newest level of the fixture device-tests.yml: 19 of 102 packages; one license cut to one line |
| `repository2-3-2026-12-18.xml` | https://dl.google.com/android/repository/repository2-3.xml, fetched 2026-12-18 | `6886f92caf3bab7b1b32011bb29826fb1f51a37f679c0161852c7ead702752b4` | the platforms;android-* packages of the same levels: 15 of 338 packages; only the android-sdk-license kept, cut to one line |
