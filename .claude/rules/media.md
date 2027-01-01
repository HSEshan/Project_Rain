---
paths:
  - "backend/rest_api/src/media/**"
  - "backend/libs/libs/media.py"
  - "frontend/src/media/**"
  - "frontend/src/shared/Avatar*"
---

# Media

- `rest_api/src/media/storage.py`: `LocalStorage` (the `media_data` volume Caddy
  serves) or `S3Storage` (CloudFront), chosen by `STORAGE_BACKEND`. Every image is
  `/media/{key}` on the app's origin; rows store a **key**, never a URL. Keys are
  write-once (replace writes a new key, deletes the old after commit), so both
  edges cache `immutable`.
- Everything is re-encoded (`src/media/images.py`): an allowlist of formats,
  dimensions checked before decoding (40 MP, 12000px a side), EXIF orientation
  applied, written as WebP **without EXIF**. Animated images keep one frame.
- Attachments are uploaded first (`POST /uploads/attachments`), then claimed by
  the gateway in the message's transaction, only if the sender uploaded them and
  no message holds them. `attachments.message_id` is `ON DELETE SET NULL` and the
  hourly orphan sweep (`src/jobs/runner.py`) deletes rows unclaimed for an hour. Composer drafts reset per
  channel. Body limit 10 MB at the edge, 8 MB in the app.
- `Avatar` finds a person's picture by user id in `userStore`; a failed load
  falls back to initials. `mergeUsers` merges into existing rows.
