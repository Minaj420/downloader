# Downloader — Product Specification

**Version:** v0.1  
**Status:** Approved for implementation  
**Product type:** Self-hosted media downloader  
**Primary deployment:** Docker on a private homelab, accessed over Tailscale

---

**v0.1 / v0.2 scope split (approved user decision; authoritative where older text below conflicts; deferred items are NOT implemented).** The v0.1 order is the active plan in ARCHITECTURE §59 (plan items 1–12): Q2, finding 3 naming/collision plus collection ceilings, Q3 Clear History, M6.5 text tags, M6.5 presentation/basic error texts/platform icons, last-selection memory, M7 opening (write check + S1), Plex Music/Videos with Library extra copy and safe delete, M6.7 track artwork embedding (user-moved after M7; §14), the v0.1 UI package (platform dropdown removal §4, URL select-all §4, YouTube Music Audio default §6, single audio source selector §8, History row number, source and first-added date §17 and Active/queued details in their own card §17 implemented), one focused security round, final fresh gate and Compose acceptance. Deferred to **v0.2** (section where each is specified):

- M6.6 album grouping, Various Artists and album/disc audio numbering (§13, §14); its first subset is App Library only (§13)
- browser-local `Remember last format selection` switch (§6, §23)
- Link Grab browser extension (§33)
- M6.8 metadata selection/editing (§13, §14), M6.9 external cover search (§14)
- M8 Download to this device (§11, §31, §35 item 12)
- M9-C Replace / Keep Both choice surface (§16)
- mobile polish beyond basic usability (§34; basic phone usability stays v0.1, §31)
- M9-L Library detail extras: thumbnail, extractor/source, membership (§20)
- Library multi-selection delete (§21)
- Light/Dark/System theme selector (§33)
- K2 `sessionStorage` draft restore (§6)
- analysis `Load 25 more` / `Show all` (§10); v0.1 keeps the first 25 items and the 200 selected-item cap

---

# 1. Product Goal

Downloader is a self-hosted web application that provides a clean graphical interface around `yt-dlp` and `FFmpeg`.

The application allows a user to:

1. Paste a supported media URL.
2. Analyze the media before downloading.
3. Choose between audio and video when applicable.
4. Select only formats and quality options that make sense for the actual source.
5. Download single items, playlists, or albums.
6. Save files to:
   - the application's own library,
   - Plex Music,
   - Plex Videos,
   - or the device currently using the web application.
7. Track active and queued jobs.
8. Inspect completed downloads in a structured media library.
9. Observe background activity through an optional terminal-like Activity panel.

The application must remain useful even without Plex. Files produced by Downloader should be organized, human-readable, and portable.

---

# 2. Core Product Principles

## 2.1 Source quality first

Downloader must not pretend to improve media quality.

The application should inspect available source formats and derive the available choices from them.

Examples:

- A source with a maximum video resolution of 1080p must not offer 1440p or 2160p as if they were genuine source qualities.
- Audio conversion options must not be presented as higher-fidelity versions of the source.
- `Original / Best Available` should normally be the recommended option.

Transcoding may be offered for compatibility, but the UI must clearly treat transcoding as conversion rather than quality enhancement.

No artificial upscaling is required in v0.1.

---

## 2.2 Plex-compatible, not Plex-dependent

Media organization must remain meaningful outside Plex.

A file copied manually to another computer, phone, NAS, Jellyfin server, USB drive, or another media player should still have a useful filename and metadata.

Plex is a destination, not the application's fundamental storage model.

---

## 2.3 Simple by default, advanced when needed

The normal workflow should not expose unnecessary `yt-dlp` or `FFmpeg` complexity.

Technical information should remain accessible through the Activity panel and future advanced features.

---

## 2.4 Private-first deployment

v0.1 is intended to run on a private homelab and be accessed through Tailscale.

The application does not require its own authentication system in v0.1.

However, the architecture must not make future user authentication unnecessarily difficult to introduce.

---

# 3. Supported Sources

Downloader should function as a generic frontend for `yt-dlp`, rather than being designed exclusively around YouTube.

Examples of relevant platforms include:

- YouTube
- YouTube Music
- SoundCloud
- Bandcamp
- Vimeo
- Twitch
- TikTok
- Instagram
- X / Twitter
- Reddit
- Other URLs supported through `yt-dlp`

Support is dependent on the installed `yt-dlp` version and the current state of individual extractors.

The application must not implement DRM circumvention.

Users are responsible for downloading media they are permitted to access and save.

---

# 4. Platform Selection

**Manual platform dropdown removal (approved user decision; v0.1; implemented in UI-NEW-DOWNLOAD; timing: ARCHITECTURE §59 plan item 10).** New Download removes the manual platform dropdown; the URL field and `Analyze` stay. Platform detection is automatic (the Auto Select behaviour below), and the existing Media Preview source badge (icon plus text label, see Platform icons below) stays where the detected platform is shown. Clear feedback for an invalid URL, an unsupported URL and an analysis failure stays (§5). No extra redirect or embed warning is added and no API change is requested: the backend `platform_hint` contract (ARCHITECTURE §45) is unchanged. This supersedes the UI requirements for the dropdown and for the manual-selection mismatch correction below; it does not supersede the API. The UI always sends `platform_hint: null` on an explicit `Analyze` (or analysis `Retry`) action; the dropdown, the Auto Select option label and the mismatch correction described below are no longer part of the UI. The form is laid out as URL plus `Analyze` on desktop and narrow screens.

**New Download URL select-all on click (approved user decision; v0.1; implemented in UI-NEW-DOWNLOAD; timing: ARCHITECTURE §59 plan item 10).** When the New Download URL field is non-empty, a single click on the field selects the whole text, whether it is a complete link, a partial one or an invalid URL, so pasting then overwrites the old text with the newly pasted link. The click does not start an analysis; the existing `Analyze` flow (explicit action, validation and failure feedback, §5 and §7) is unchanged. A click, the selection or a paste alone never starts an analysis. Native URL validation and keyboard use are unchanged. No API change.

**New Download URL Paste button (shelved; v0.1; UI-URL-PASTE-REMOVE).** There is no custom `Paste` button in the URL field, and the UI does not read the clipboard programmatically. Select-all on click and the browser's built-in paste (Ctrl/Cmd+V and the paste menu) stay. Native URL validation and `Analyze`/Enter are unchanged. No API change.

Historical record (superseded by the removal above; not the current UI): the New Download screen included a platform dropdown.

Default:

`Auto Select`

Example:

```text
Platform
[ Auto Select ▼ ]

URL
[ https://... ]

[ Analyze ]
```

Possible platform choices:

```text
Auto Select
────────────
YouTube
YouTube Music
SoundCloud
Bandcamp
Vimeo
Twitch
TikTok
Instagram
X / Twitter
Reddit
Other
```

## Auto Select

This is the default and expected normal workflow.

The backend should let `yt-dlp` determine the appropriate extractor.

## Manual selection

UI part superseded by the implemented v0.1 dropdown removal above (the `Use SoundCloud` correction example included); the backend hint behaviour stays as recorded in ARCHITECTURE §45.

The user may explicitly select a platform.

Manual selection acts as an override/hint rather than creating an entirely separate downloader implementation.

If the selected platform conflicts with the detected source, the application should provide a useful correction rather than failing unnecessarily.

Example:

```text
Selected platform: YouTube
Detected platform: SoundCloud

[ Use SoundCloud ]
```

**Auto Select display (approved; implemented in M6.5-UI-AutoPlatform).** While the selection stays Auto Select and the current URL has a successful matching analysis, the native select's selected `auto` option reads `Auto Select — <backend detected_platform_label>`; the option value and the manual options are unchanged. The label is derived from the current result only: it disappears on a changed input, a pending or a failed analysis. It never becomes a manual override (the platform hint sent with a later analysis stays absent unless the user explicitly picks a platform). This display lived in the dropdown and was removed with the dropdown removal above (implemented); the Media Preview source badge remains.

**Platform icons (approved for v0.1, timing: ARCHITECTURE §59 plan item 5; implemented in the Media Preview badge).**
- Source (user-approved): the 10 Simple Icons SVGs from https://simpleicons.org, copied as local frontend assets (`frontend/src/assets/platforms`; no CDN, no dependency).
- Attribution and licenses: see [NOTICE](NOTICE). Platform names and logos are trademarks of their respective owners, used for identification only, with no endorsement (no legal clearance is claimed).
- Display: the icon is decorative and sits beside the visible platform label, shown white on the existing blue badge. `check:contrast` does not directly cover this icon/badge pair. Shorts use YouTube; unknown/Other stay text only; an icon is never the only semantic carrier of the platform (the text label stays).

---

# 5. Extractor Failure Handling

There will be:

- no background extractor health polling,
- no periodic health checks,
- no "last successful use" dashboard,
- no extractor uptime history in v0.1.

Extractor validity is determined during real user actions.

When an extractor fails, the user must receive a human-readable application message.

Example:

```text
Could not analyze this URL

The selected extractor could not retrieve media information.

Possible causes:
• The site may have changed
• yt-dlp may need an update
• The content may require authentication
• The URL may not currently be supported

[ Retry ]
```

More specific errors should be shown when they can be determined reliably.

Examples:

- Authentication required
- Unsupported URL
- Geo restriction
- Media unavailable
- Extractor error
- Network error

Raw Python exceptions should not be used as the primary user-facing error message.

Technical details of job failures stay in the Activity panel (§18).

**View Activity removed (approved; planned UI change, not implemented):** the analysis-failure example no longer requires a `View Activity` action or button; the error message and `Retry` stay. Queue/history Activity (§17, §18) is unchanged. Timing: ARCHITECTURE §59 plan item 5. Masked extractor error detail remains finding 19.

---

# 6. New Download Flow

The main workflow is:

```text
Select platform
        ↓
Paste URL
        ↓
Analyze
        ↓
Detect source type
        ↓
Single item OR playlist/album
        ↓
Choose Audio / Video
        ↓
Choose quality / format
        ↓
Choose destination
        ↓
Add to Queue
        ↓
Download
        ↓
Post-process
        ↓
Save
        ↓
Library / Device
```

The `Select platform` step is removed by the implemented v0.1 dropdown removal (§4); detection stays automatic.

**YouTube Music default mode (approved user decision; v0.1; implemented in UI-MEDIA-KIND; timing: ARCHITECTURE §59 plan item 10).** Authoritative user decision (today's wording): "albüm ve listeler de dahil. kural basit. link yt musicden geliyorsa audio ön seçili olur. yt musicdeki liste videolardan oluşmuş da olsa." The rule is simple: a link that comes from YouTube Music preselects Audio, albums and lists included, even when a YouTube Music list is made of videos. The signal is the backend's existing `detected_platform === youtube_music` of the new analysis (the backend matches the exact `music.youtube.com` host of the original URL); the UI adds no URL heuristic and no child probe. Video stays selectable and video quality options are shown (and, for a collection, posted) only when Video is chosen.

- **Collection.** A new selectable YouTube Music collection starts with Audio selected, even if its flat preview children are videos or carry no stream data. Video can be chosen; the collection quality picker appears and `max_height` is posted only in Video. Other collections keep the explicit, undefaulted choice, and a legacy read-only preview stays read-only.
- **Single item.** For a YouTube Music single item Audio is preselected. In the exceptional case that it has no audio-only stream, an understandable empty state is shown, Download stays disabled, and Video is selectable when the source has video; no audio is extracted from a video stream and the kind is never switched silently. Other single sources keep the kind of their first valid format as the default; a source without formats creates no job.
- **Reset and persistence.** A new analysis (the same analysis id included) returns the mode to its default; an old live format, output profile, Plex destination or opt-in of the kind left never comes back. The existing last-selection rules (§6 below) are unchanged; the mode itself is not stored, and a mode switch alone writes nothing to `localStorage`.

**Single-item Audio / Video choice (approved; implemented in UI-MEDIA-KIND).** For a single item, the top of Format & Destination has an accessible Audio / Video mode, like the collection one: only the source and output options of the selected type are shown, video quality only for Video, and the selected type's valid variant and compatible output profile are what is posted (no new job API field, no format-mapping change). A type without a source is not selectable (the type that was preselected stays shown with its empty state). Inside Audio the source choice is the compact single audio source selector of §8 (implemented separately in UI-AUDIO-SOURCE).

**New Download state across navigation (observed; draft restore approved; planned, not implemented).** The analysis, selection and job card are lost on tab navigation or F5. The Queue page (§17) restores access to jobs from the server but does not by itself solve this. Approved (user decision): a `sessionStorage`-based draft restore (K2) for New Download, **deferred to v0.2** (not v0.1, not part of Q2; not implemented). The technical sketch (only `analysis_id` plus minimal identifiers, safe clear on 410/expired) in ARCHITECTURE §59 stays a proposal, not an approved design. Approved condition: after a new analysis, the old job card may be cleared only once Queue actually delivers access to cancelled single-job Retry (§17; the history lives in Queue).

**Remember last selection (approved for v0.1; implemented in M6-LastSelection, user Compose smoke status: STATE.md).** New Download remembers the user's last choices in the browser (`localStorage`); there is no server-side preference storage and Settings defaults stay fixed in v0.1. Only choice identifiers are kept, never raw URLs or full metadata. A remembered choice is applied only when it is still available for the current source; otherwise the default is used. This is separate from the draft restore above (v0.2); it stays v0.1 (ARCHITECTURE §59 plan item 6). Technical details in ARCHITECTURE §47.

**Remember last format selection switch (approved user decision; v0.2; planned, not implemented).** A browser-local Settings switch `Remember last format selection`, ON by default. ON keeps the remember-last-selection behaviour above; OFF starts each new analysis with the normal defaults. It is not a server-side setting. v0.1 keeps the current behaviour with no switch.

---

# 7. URL Analysis

No download should begin immediately after pasting a URL.

The application must first analyze it.

The analysis should attempt to retrieve:

- detected platform,
- extractor,
- media title,
- thumbnail where available,
- uploader / artist,
- duration,
- available audio formats,
- available video formats,
- available resolutions,
- codecs where useful,
- estimated file size where available,
- playlist/album information,
- number of playlist items,
- track metadata where available.

The UI should then be generated from actual source information.

---

# 8. Audio Downloads

Audio mode should support source-aware choices.

The preferred default should be:

`Original / Best Available`

Audio mode downloads a source-provided audio-only stream directly, for both single downloads and collection items. It does not download a video or a combined audio/video stream to extract its audio, even if no usable audio-only stream is available.

Source selection and output choice are separate. The source selection picks which available source stream is downloaded; the output choice picks the final audio format. Required first audio output set for new downloads (approved; planned, not implemented):

- `Original / Best Available` (default)
- MP3
- WAV
- M4A
- Opus
- FLAC

Each format uses one fixed quality profile; v0.1 has no bitrate slider. The exact fixed encoding parameters of those profiles are recorded only in ARCHITECTURE.md (output profile section, "Fixed conversion encoding profiles"); they apply only when a stream is encoded, not to copied/remuxed streams or `Original`.

Conversion is offered for compatibility, not quality. WAV and FLAC do not improve a lossy source, and a lossless target does not restore quality already lost in the source. By default `Original / Best Available` avoids unnecessary re-encoding; other output choices are not a quality increase. Copy/remux and lossless conversion can also preserve quality, while lossy re-encoding can add further loss, and no conversion restores quality already lost in the source. A different output choice does not by itself imply forced re-encoding or loss; the UI must still describe it as a conversion rather than an improvement.

For a playlist/album job, Audio / Video mode and the output format/profile are chosen once at collection level, defaulting to `Original / Best Available`. The backend resolves that preference against each selected child's source. Original / Best Available preserves the most suitable available/native result; final containers and codecs may differ between children.

Explicit conversion applies to new single and collection downloads, and only to the selected children of that new job, never to existing Library media, uploaded files, or files from past jobs. Existing Library bulk conversion/reprocessing is a separate future workflow. Per-child output profiles are out of scope for v0.1; the one chosen output applies to the whole collection.

The application must not imply that increasing a numeric bitrate creates quality absent from the source.

FFmpeg may be used for conversion, remux and other final media processing. Embedded text tags are written through a thin Mutagen integration instead (§14; implemented for single audio downloads and audio collection children).

M6 decision (approved; planned, not implemented, except the WebM-contained Opus → `.opus` remux, which is implemented in M6.5b/c for single and collection Original audio-only downloads): `Original / Best Available` audio preserves source quality. Opus audio delivered inside a WebM container is remuxed losslessly into an `.opus` container; AAC/M4A is kept as-is. MP3 or AAC re-encoding is not a default behaviour; it happens only when the user explicitly selects a conversion output. Unsupported or unknown source codecs and missing encoders are handled in later technical design, and no encoder is guaranteed on every FFmpeg build. Past Library items are not reprocessed.

Explicit conversion failure (approved; planned, not implemented): when the user explicitly selected a conversion output and that target cannot be produced, the job (or collection child) fails. The application never silently publishes or completes with the original in a different format. This is separate from the optional tag/artwork and `Original` remux fallback in §14.

Single audio source selector (approved; v0.1, timing: ARCHITECTURE §59 plan item 10; implemented in UI-AUDIO-SOURCE): when Audio is selected for a single download, the UI shows a separate, compact source selector that is collapsed by default. Its default is `Best Available`, meaning the most preferred usable audio-only stream in yt-dlp's source ordering — not the first row shown on screen and not a cross-codec bitrate comparison; the backend provides it as the reserved `audio-best` choice of new single analyses (ARCHITECTURE §10). While collapsed it shows the selected codec and, when known, the approximate bitrate, and whether the choice is automatic or manual. When expanded, the available source choices are grouped by their available codec (for example Opus, AAC); each choice shows its source bitrate and exact or estimated size when known, and the container is secondary information; the automatic choice is not repeated in that list. The user can still change the source manually and return to automatic selection. An older stored analysis without `audio-best` defaults to its first listed audio source and does not call it automatic. A new analysis (the same analysis id included) or an Audio / Video switch returns to the default and collapses the selector; a source choice is never stored in `localStorage`. The output format choice remains separate, and download and conversion behaviour is unchanged. Collection (playlist/album) behaviour is unchanged.

---

# 9. Video Downloads

Video options must be derived from formats actually available from the source.

Example:

```text
Best Available
1080p
720p
480p
360p
```

If the source maximum is 1080p:

- 1440p must not appear as a genuine quality option.
- 2160p must not appear as a genuine quality option.

**Quality ceilings (approved; technical clarification of the example above).** The quality list is a set of ceilings, not exact qualities; the exact-quality reading of the list above is superseded. The `Up to Xp` wording in the app (English) is equivalent to "En fazla Xp".

- **Short edge (single and collection).** A ceiling is a short-edge ceiling: the short edge is the smaller of width and height (height for landscape, width for portrait), so a 1080×1920 vertical video fits `Up to 1080p`. The UI reads only the normalized numeric `width`/`height` of each format and never parses display labels or `resolution_label`; the backend may fill a missing numeric dimension from the raw source resolution field it recognises (such as `1920x1080` or `1080p`) under its existing normalization rule, so those numeric fields are the single source of truth for single and collection alike.
- **Single item (source-aware).** Offered ceilings come only from the concrete selectable formats in the current analysis, drawn from 144/240/360/480/720/1080/1440/2160 and labelled `Up to Xp`. A format's short-edge bound is its smallest known positive dimension; if only one positive dimension is known, it is used as a safe upper bound, and a format with none proves nothing. Each ceiling X selects the fitting format (bound `<= X`) with the largest short edge; ties keep the analysis order, and the synthetic `Best Available` clone is not part of that candidate pool. A concrete variant is what is posted, unchanged; the output format is chosen separately and kept.
- Non-standard sizes (for example 608, 858) get no row of their own. If the highest known short edge is not a standard value, it is shown under the smallest standard ceiling that covers it (608 → `Up to 720p`, 858 → `Up to 1080p`). This never means an exact 720p/1080p result and never upscaling. No ceiling above that top ceiling is offered, and a lower ceiling appears only when a source format fitting it exists. Two ceilings may resolve to the same variant; they remain separate choices.
- `Best Available` is the default and the first row, with a plain label. Every concrete quality row may show the representative format's exact file size, or an approximate one marked `~`, as secondary information (a format representing several ceilings shows the same estimate on each). The selected row may additionally reveal the real source size (such as 1080×1920), only when both dimensions are known; there is no separate exact-quality mode. If no reliable dimension exists, only `Best Available` is offered and no imaginary ceiling is shown. If the source exceeds 2160, `Best Available` may be higher while the ceiling list ends at 2160, offered only if a format actually fits 2160 or below.
- Collection-level ceiling picker (finding 20; user decision, implemented in M6-Q20): collection video offers a fixed ceiling list `Up to 2160p` / `1440p` / `1080p` / `720p` / `480p` plus the default `Best Available`, without per-item height or probing; audio collections have no such picker. A source format fits when its smallest known positive dimension is `<= X` (so 1080×1920 fits `Up to 1080p`; 2160×3840 does not fit `Up to 1440p`), and a format with neither dimension known never proves a fit. For each selected child the backend picks the best fitting eligible format; if the child has none, it uses exactly that child's `Best Available` choice, which may then exceed the chosen ceiling (the collection-only out-of-ceiling fallback exception; single items never exceed their offered ceiling). There is never upscaling or resizing, and a child with no eligible video format at all still fails as an invalid variant. This is the authoritative statement of collection ceiling semantics.

Where video and audio streams are separate, the backend may use `yt-dlp` and FFmpeg to produce the final playable media file.

Collection-level video profiles such as `Best Available` or `Up to 1080p` resolve independently against each selected child's available source formats. A child below the requested ceiling uses an appropriate available quality, never upscaling. A profile is a source-aware preference, not a promise of identical quality, container, or codec across the collection. This source-quality preference is distinct from the output container/codec choice below.

Required first video output set for new downloads (approved; planned, not implemented):

- `Original` (default): source-aware; merges stay in the existing mp4/mkv-style containers chosen for the source.
- `MP4 (compatible)`: the result must be a real H.264/AAC MP4. Compatible streams are copied/remuxed where possible and transcoded only when needed. The fixed x264/AAC encode settings used when transcoding are in ARCHITECTURE.md ("Fixed conversion encoding profiles").

Explicit MKV and WebM outputs are outside the first set. Resolution/quality is limited to what the source offers, with no upscaling. For a collection, the one chosen output applies to all selected children, not per child. If an explicit MP4 selection cannot be produced, the job/child fails as described in §8. Transcoding is conversion for compatibility, not quality improvement.

---

# 10. Playlist and Album Support

Playlist and album support is part of v0.1.

After analysis, the user must be able to inspect the discovered items before starting the job.

Example:

```text
Album / Playlist

8 items

☑ 01 — Track One
☑ 02 — Track Two
☑ 03 — Track Three
☑ 04 — Track Four

[ Select All ]
[ Deselect All ]
```

Analyzed, selectable items may be selected by default, subject to the selection limit below.

Users must be able to exclude individual items.

v0.1 has a hard cap of **200 selected items per job**, enforced by the backend as well as the UI. This is not a limit of 200 total items in the source collection.

`Select All` selects only the currently available, analyzed, selectable items, within that cap. It must not silently include unseen, unanalyzed, unavailable, or over-cap items. For large sources the UI must explicitly explain the v0.1 selection limit and the scope of the available selection; it must not imply that the entire source will be downloaded. Analysis retrieval and any pagination strategy remain technical design follow-ups, not requirements established here.

**User decision (deferred to v0.2; not implemented):** `Load 25 more` (+25) and `Show all` (at most 200 items), a waiting state while loading, selections preserved, and a short note when the source is longer. **v0.1 keeps the current behaviour: the first 25 items are analyzed and shown, with the 200 selected-item cap above unchanged.** No API design exists (ARCHITECTURE.md §59).

Each collection job uses one collection-level Audio / Video mode, source-quality preference and output choice as described in sections 8–9; individual output profiles are not available in v0.1.

The UI should show available metadata before download when possible.

Entire channel/profile bulk downloads are out of scope for v0.1.

---

# 11. Destinations

The download configuration must expose:

```text
Save to

○ App Library
○ Plex Music
○ Plex Videos
○ Download to this device

☐ Keep a copy in App Library
```

**Destination and media kind (approved user decision, M7-PlexDownload).** For single and collection downloads alike, Plex Music accepts audio only and Plex Videos video only; App Library accepts both and stays the default. A collection follows its Audio/Video mode (explicit, except that a YouTube Music collection starts on Audio, §6). The backend enforces this independent of the UI. A Plex destination is selectable only when it is configured and passed this startup's write check (§23); otherwise the request is rejected explicitly. That startup result is no guarantee of a later write: an actual write failure is reported clearly without exposing paths. Current behaviour (implemented): Plex Videos files are placed flat directly under the configured Plex root; new Plex Music audio files go into their own subfolder under the configured Plex Music root per "Plex Music folder layout" below (no App Library fallback, existing files are never overwritten). Retry and restart recovery keep the job's destination. When the mode or the draft changes so that a chosen Plex destination no longer fits, the UI returns to App Library.

## App Library

Stores the physical media inside Downloader-managed storage.

## Plex Music

The final processed media is placed into the mounted Plex Music library.

**Plex Music folder layout (approved user decision, M7-PlexLayout; implemented).**

- By default, each new Plex Music audio download goes into its own subfolder. This applies to single tracks and to tracks of collections.
- Plex Music collections only: an explicit, default-off user option `Save selected tracks to one album folder` makes the selected tracks of that single job be written to the same folder. The user does not need to select the whole album. For a mixed list, if the user turns the option on, all selected tracks are written together and Plex may show them as one album.
- A Plex Music folder name combines a readable title and a stable identifier (user decision: readable title plus fixed identity). The title is for readability only; the folder is not inferred as an album from it, and no automatic album recognition or grouping is done. Shape: `Track Title [item-…]` per collection track, `Title [job-…]` for a single download or a grouped collection (collection title); the full form is in ARCHITECTURE §31 "Folder name format (N2)".
- Separate jobs do not automatically share an existing folder. There is no automatic album recognition or grouping.
- Plex's scanner is not guaranteed to treat every folder as a separate album.
- Existing files are not moved or reprocessed, tags are not changed by this rule, and no Plex scan is triggered.
- Plex Videos, the main App Library and the `Keep a copy in App Library` copies keep their existing layout and behaviour unchanged.
- Existing rules stay: existing files are never overwritten, there is no App Library fallback, and the current destination and Retry behaviour is not removed.

## Plex Videos

The final processed media is placed into the configured Plex video destination.

## Download to this device

The server prepares the final file.

Once ready, the browser receives it as a standard browser download.

Downloader must not attempt arbitrary direct filesystem writes on the phone/computer.

**Scope:** this destination (M8) is deferred to **v0.2** and is not implemented; v0.1 shows it honestly as coming later (§22).

## Keep a copy in App Library

This option means an actual additional physical copy.

The Library database may reference media stored in Plex without requiring duplication.

**Copy failure after a successful Plex write (approved user decision, M7-LibraryCopySpec).** When the copy is written successfully, it remains an actual additional physical copy. If the primary Plex write succeeds but the requested additional App Library copy cannot be written, the download completes with a user-visible warning; the Plex file and its single logical Library item are retained, and the missing App Library copy is not represented as present. This rule applies to single downloads and independently to each collection item.

**Availability, cancellation and warning visibility (approved user decisions, M7-LibraryCopyPolicy).**

- The `Keep a copy in App Library` checkbox is shown only when Plex Music or Plex Videos is selected. The backend rejects an API request that asks for the extra copy with App Library as the primary destination.
- For a Plex job with the extra copy requested, if cancellation is requested after an item has already been published to Plex successfully, that item is finished and its App Library copy is attempted. This also applies to a single download that has already been published to Plex. Plex-only behaviour (no extra copy requested) is unchanged.
- Collection scope (planned, not implemented): this is a narrow exception to the locked Parent Cancel contract (§17; ARCHITECTURE §19), which otherwise permits no child completion or catalog insert after a durable Parent Cancel. The exception applies ONLY to an extra-copy-requested Plex child that was successfully published to Plex before the cancellation; such a child may still complete, receive its catalog entry and have its App Library copy attempted. Parent Cancel cancels only still unsettled children not yet published to Plex; already failed children keep their states and reasons, and already completed children, their outputs and catalog entries stay immutable. Parent precedence, Retry, startup recovery, shutdown settlement and other jobs are unchanged. The durable Parent Cancel marker, child statuses and catalog references are affected only by this documented exception for an in-flight successful Plex publication; the history and Library read paths and the claim/progress/completion/settlement/Retry/recovery write paths are not changed by this decision record, and it introduces no new persistent field or runtime change.
- When the extra copy cannot be written after a successful Plex write, the user-visible warning required above is shown in Activity; in a collection it identifies the affected item.

The actual additional physical copy and the single logical Library item requirements above remain unchanged.

---

# 12. Plex Behaviour

Downloader does not need Plex API integration in v0.1.

After a completed media file is moved into the correct Plex directory, Downloader will rely on Plex's normal library scanning behaviour.

No explicit Plex scan trigger is required.

---

# 13. Music Filesystem Organization

Music files must be organized using meaningful artist/album/track names.

Preferred structure:

```text
Music/
└── Artist/
    └── Album/
        ├── 01 - Track Name.ext
        ├── 02 - Track Name.ext
        ├── 03 - Track Name.ext
        └── cover.jpg
```

Example:

```text
Led Zeppelin/
└── Led Zeppelin IV/
    ├── 01 - Black Dog.m4a
    ├── 02 - Rock and Roll.m4a
    ├── 03 - The Battle of Evermore.m4a
    └── 04 - Stairway to Heaven.m4a
```

`cover.jpg` in the tree above is conditional: it appears only when a cover has been selected for that album folder under the artwork rules in §14, and it is not created otherwise.

Generic names such as:

```text
01 Track
02 Track
03 Track
```

must not be used when real titles are known.

M6 decisions (approved; planned, not implemented). The M6.6 grouping/numbering rules and the M6.8 edit UI below are deferred to **v0.2**; v0.1 keeps the current naming:

- Artist and album come only from explicit source metadata or user-provided metadata. They are never invented from the title, the channel name is never used as the artist, and a playlist name is not automatically an album.
- Artist folder (approved; planned, not implemented): an explicit album artist takes priority; otherwise the first name of the structured `artists` list; if there is no list, the single source text as-is. A name is never split on `&`, commas or `feat.`.
- Various Artists (approved; planned, not implemented): within one reliable album group, different explicit album-artist values resolve to `Various Artists`. A missing album artist alone is not an inconsistency. Grouping and preparation are the separate M6.6 task; today's child probe only fetches metadata when a child's turn comes. What counts as a reliable group and how a multi-name `album_artists` list becomes a folder value are M6.6 detail decisions and no hypothetical rule is defined here. There is no Library-wide merging by album name and no later moving of files.
- When artist or album is missing, the current flat audio layout is kept and the missing `Artist/Album` folders are not created. No placeholder folder or tag such as `Singles` or `Unknown Artist` is added. When the track name is missing, the source title is used; no automatic title cleanup.
- Audio `NN` numbering (approved; planned, not implemented): a generic audio playlist uses the original source order, and numbers of unselected items are not compacted. Inside a reliable album group with a known track number, `1-01 - Title` is used when the album is known to be multi-disc and `01 - Title` when it is known to be single-disc; an unknown track number is never invented, and when the disc count is unknown multi-disc is not assumed. Playlist source order is never written as the embedded track tag. Video numbering (M6.3) is unchanged. This is a filename rule; it does not by itself decide the embedded track-number tag.
- No automatic title cleanup is applied (for example removing `Official Video`, `Live`, `Remastered`). The name is an explicit source track name or the source title, and the user can edit it manually.
- Edit UI is a technical/UX design follow-up (M6.8).

**M6.6 first subset (approved user decision; v0.2; planned, not implemented).** M6.6 stays v0.2. Its first subset applies only to App Library and only to new audio albums that are reliably identified; they use the `Artist/Album/Track` layout above. Ambiguous metadata and mixed lists keep the current layout. No tags or folders are invented, existing files are not moved, nothing is overwritten, and Plex paths are not changed by this subset. The existing M7 real Plex Music scan and its conditional smallest-layout follow-up if tags prove insufficient (ARCHITECTURE §59 plan item 8) stay unchanged. No design or timing is set here for `cover.jpg` or for the reliable-group heuristic.

---

# 14. Music Metadata

Where metadata can be determined reliably, files should contain embedded metadata such as:

- Title
- Artist
- Album Artist
- Album
- Track number
- Total tracks where available
- Disc number where available
- Year/date where available
- Artwork where available and appropriate

Users should be able to inspect or correct important album metadata before the download when automatic metadata is uncertain (the M6.8 edit UI is v0.2; v0.1 writes the M6.5 text tags and the M6.7 track artwork for supported new audio tracks).

M6.5 text tags (approved; implemented for single audio downloads in M6.5-T3 and for audio collection children in M6.5-T4; M6.5 stays open for the user's real-use Docker Compose smoke result and the full gates): embedded text tags are written with the existing third-party Mutagen library, not by hand-written format code: MP3 ID3v2.4, M4A MP4 atoms, FLAC / Ogg Vorbis / Opus Vorbis comments. Minimum fields only; there is no genre/composer field and no provider framework.

- `TITLE`: the source track name, otherwise the source title. `ARTIST`: every normalized source name, kept as a natural multi-value tag of the format; the current normalizer limits are not promised to be lifted. `ALBUM` and `ALBUMARTIST`: only explicit source or user data. Track and disc numbers: only known values. Date/year: source release data, never the upload date.
- Total tracks and total discs are not in `SourceMetadata` today and M6.5 does not derive them. Playlist source order is never written as an embedded track tag.
- Preservation (user decision): only supplied fields are updated. Other embedded tags stay, including managed fields with no supplied value, existing artwork and already known track/disc totals.
- WAV and the Original WebM fallback (§14 remux fallback) are outside tags and artwork. Video and other unsupported containers are outside this audio-tag scope. An unsupported format is not presented as an error, and no remux or transcode is done just to carry a tag.

M6.7 track artwork (approved; v0.1, user-moved to run after M7 Plex work and before focused hardening and the final gate so newly downloaded audio tracks carry their embedded source thumbnail; implemented for supported new single audio downloads and audio collection children; closure awaits the user's real-use Docker Compose smoke result and the gates): by default a track's own source thumbnail image is embedded as a square crop; the general playlist image is not used. Existing embedded cover (user decision): if the file already has an embedded front cover, that cover is kept byte for byte and no new cover is added; otherwise the track's own thumbnail is square cropped and added as the front cover. Other embedded pictures and all other tags stay. A valid thumbnail is embedded even when the track has no text metadata. Supported formats get a native cover (MP3, M4A, FLAC, Ogg Vorbis, Opus); a missing thumbnail leaves the normal text-tag flow unchanged, and a broken thumbnail or a failed image/cover step completes the download with an Activity warning under the failure rule below. It applies to supported new single audio tracks and audio collection children; existing Library items are not reprocessed. A missing or broken cover never blocks the download. WAV, the Original WebM fallback, video and other unsupported containers stay outside artwork (see above), and the tag/artwork failure policy below is unchanged. Embedding a track's own thumbnail does not depend on album grouping (M6.6). Removing or replacing a cover is future M6.8 functionality (v0.2) on its selection screen. The earlier rule that every source cover requires an explicit selection is superseded and is not an active rule. An album-wide `cover.jpg` is not chosen automatically when tracks have different thumbnail covers; the `cover.jpg` example in §13 is conditional on an album folder under the existing rules, and the album-wide selection detail stays an open follow-up (not a v0.1 acceptance requirement; its timing is not decided). For a playlist with different albums, one cover is never applied automatically to all tracks. Format support is not guaranteed.

Alternative cover search (M6.9; approved; deferred to v0.2; not implemented): external search runs only when the user explicitly asks for it on the M6.8 selection screen, never automatically. The UI offers editable artist/album fields and searches an external catalog. Candidates are shown with source/release information and, where verifiable, resolution; the user still chooses the external candidate. High pixel size is not proof of the correct release. There is no silent search, selection, or replacement, and choosing a cover does not change other metadata on its own. A failed search or a missing cover never blocks the download. This is the last separate M6 sub-task and is not started: provider and rights terms must be clarified when M6.9 integration is reached; no new rights research or provider decision is made now.

Order of work: M6.5 text tags (v0.1) → M7 Plex work (v0.1) → M6.7 track artwork (v0.1, after M7) → v0.1 UI package (ARCHITECTURE §59 plan item 10; not metadata work) → focused hardening and final gate (v0.1). Deferred to v0.2 and not withdrawn: M6.6 grouping decision and paths → M6.8 selection/editing → M6.9 user-triggered external search.

Library note: Mutagen is GPL-2.0-or-later. That is not a blocker for personal use; a distribution/project-license compatibility note remains open, and this is not a legal approval.

Provider and rights status: MusicBrainz search plus Cover Art Archive is only the first provider candidate, as a single chain rather than two independent catalogs. It is not a final provider choice and no integration is complete. No new provider framework, plugin system or separate service is planned. The application will be distributed as open source; code, data and image licenses are separate, open source does not automatically mean non-commercial, and covers are not bundled with the software package. API access or a user's selection does not replace copyright permission, and rights for external preview/cache/embed are not yet verified. The research is not full legal approval. Official terms: https://musicbrainz.org/doc/MusicBrainz_API , https://musicbrainz.org/doc/About/Data_License , https://musicbrainz.org/doc/Cover_Art_Archive , https://metabrainz.org/supporters/account-type .

Tag or artwork processing failure (approved; implemented for text tags and M6.7 track artwork in single audio downloads and audio collection children): tagging runs on a separate staged candidate copy and has two branches. (1) If tagging and the re-read verification succeed, the verified candidate is published through the normal storage containment, conflict and catalog path. (2) If tagging fails, the failed candidate is never published; the sound prepared output from before tagging is kept intact and published through the same normal storage containment, conflict and catalog checks, and the job completes with an Activity warning. A ready explicit MP3/M4A target never reverts to the old pre-conversion source format. Cancellation, security, storage and catalog errors are not swallowed by this fallback. `Original` audio remux failure is not covered here; it is governed only by the separate paragraph below. This fallback never replaces an explicitly selected conversion (§8–9): if the selected target output is ready and only optional tagging/artwork fails, the target is kept and the pre-conversion source format is not restored; if the selected target cannot be produced, the job/child fails.

`Original` audio remux fallback (approved; implemented in M6.5b/c for single and collection downloads): this is a separate rule from the tag/artwork rule above and does not narrow or widen it. When Original audio is WebM-contained Opus and the lossless `.opus` remux is attempted, the safe original WebM file is published with an Activity warning only if FFmpeg actually ran, failed with a non-zero exit, and the job was not cancelled. The file is still published through the normal storage containment, conflict and catalog checks; if any of those fail, the job/child fails and the safe original is not published without them. This is a narrow, user-accepted exception: a disk or permission error inside the FFmpeg process may fall under this general warning, so there is no guarantee that storage errors are always reported separately. Cancellation and direct security, storage and catalog errors are never swallowed. FFmpeg not being found, a timeout, a failed target safety check, a failure to start FFmpeg, a missing, empty or unverifiable output, and any unclassified failure are not covered by the fallback; the job/child fails. If the explicitly selected output cannot be produced, the job/child fails; there is no silent fallback to another format or source, and no UI to change the format or retry with a different choice. This rule is not limited to single downloads; the order in which single and collection downloads implement it is not part of this specification.

Downloader must avoid confidently inventing metadata from ambiguous titles.

---

# 15. Video Filename Rules

Standalone video:

```text
Title.ext
```

Video inside a playlist:

```text
01 - Title.ext
02 - Title.ext
03 - Title.ext
```

In a playlist, `NN` follows the original source playlist order; numbers of unselected items are not compacted (M6.3, implemented for collection video files: the persisted `source_order` with at least two digits and no compaction; standalone video and audio filenames are unchanged; audio numbering is approved but planned, see §13, and does not change video numbering). Automatic title cleanup is not applied; the title is the source title, which the user can edit (manual name editing UI planned, not implemented).

Technical IDs such as a YouTube video ID should not be included in the visible filename by default.

Source IDs and URLs should remain available in application metadata/database records.

---

# 16. Filename Conflicts

Default behaviour:

`Skip Existing`

Additional options:

- Replace
- Keep Both

The application must never silently overwrite an existing media file.

**Video naming and collision results (approved).** In v0.1 a video file name carries the measured actual resolution of the produced file: `Title (720p).mp4` (3a, implemented). When a name collides with an existing file, the new file is numbered safely with `(2)` and the existing file is never silently overwritten (3b-1, implemented).

**`Already exists` result (approved; deferred to after v0.1).** The intended result for a request that is exactly the same as an existing one is to keep the existing file and show the job as `Already exists`, not `Completed`. This is a user-visible result decision only: no new database state enum and no new API shape has been chosen yet. **Timing (user-approved decision, M6-Q3b-2 deferral):** the single-download `Already exists` result (3b-2) and the collection `Already exists` result (3c) are deferred to after v0.1. v0.1 keeps the safe `(2)` numbering (3b-1) and the measured real video resolution in the file name (3a) exactly as implemented; there is still no silent overwrite. **Future note (not a decision, no implementation):** `yt-dlp --download-archive` remembers a previously successful extractor and video_id pair and does not look at the format or file contents. An adaptation for this application could use a candidate key of source identity + media type + output profile + actual video height or audio format and codec + extension, possibly as a simple DB record kept in sync with Library deletion. If the path in a matching catalog record points to an existing file the result is `Already exists`; if the file is missing the item is downloaded normally. There would be no file identity, size, mtime or content verification, so external changes to files are a known limit. When a real need appears, collections come first. This note creates no new decision or implementation task. Planned supersede notes for deprecated behaviour: showing a differently-qualified request as successfully completed from an existing path (finding 3) is superseded by these rules. Note that distinct logical Library rows sharing one physical file are not data corruption: the current skip-existing test contract is deliberate and stays until a storage/catalog contract task decides otherwise; presenting the wrong quality as a successful result from an existing path is a separate defect.

**Replace / Keep Both choice surface (open; deferred to v0.2; user-transferred spec audit).** Where the user chooses Replace or Keep Both (per job, default in Settings, or both) is undecided; v0.1 keeps the Skip Existing default and the safe `(2)` numbering above, with no silent overwrite and no user-facing Replace / Keep Both choice; the `Already exists` result is deferred to after v0.1 (see the timing note above). The M9-C design task (v0.2; ARCHITECTURE §59) covers only the Replace / Keep Both behaviours and this choice surface. The correctness of the approved resolution suffix and `(2)` rules above (3a/3b-1) stays with the finding 3 expert task, delivered before M6.5; the `Already exists` result (3b-2 / 3c) is deferred to after v0.1. M9-C must preserve and align with that contract. There is no joint delivery, and the pre-M6.5 work does not depend on M9. No conflict primitive is implemented by this record.

---

# 17. Queue

Queue management is required in v0.1.

Required job states:

- queued
- analyzing
- downloading
- post-processing
- completed
- failed
- cancelled

Required actions where appropriate:

- Cancel
- Retry
- ~~Remove~~ and ~~Clear Completed~~ — superseded (approved) by the Clear History decision below; there is no per-job remove.

**Queue page status and decisions.** The server-backed Queue list with Cancel/Retry (Q1) and Q2 cancelled single Retry are implemented (smoke status: STATE.md); Q3 Clear History is not (current status: STATE.md). It is a v0.1 required capability (ARCHITECTURE §59, which holds the technical details and the active order). All items below are approved decisions, **planned, not implemented**, unless marked otherwise; the items marked implemented (inline History details close, multiple History details, History row number, source and first-added date, Active/queued details in their own card, cancelled single Retry) are current behaviour:

- The page lists active, queued and history jobs with Cancel and Retry (parent-only for collections, per-child UI stays out of scope).
- **Clear History** replaces the old Remove / Clear Completed actions. There is no single history/job deletion and no per-job delete endpoint (user-settled). The full product decision is the Clear History block below.
- **Inline History details close (approved and implemented presentation behavior; M6.5-UI-History-Close):** the inline History details panel has no `Close details` button; the History row's `Details` / `Hide details` button is the single toggle for it (keeps its focus and ARIA). `Close details` stays only on the top panel (a rowless Active job, or a History job whose row is not in the loaded list). Retry and error placement are unchanged; selection is superseded by the multiple History details rule below.
- **Multiple History details (approved and implemented presentation behavior; M6.5-UI-History-Multi):** only History may have several inline details panels open at once; each opens and closes independently with its own row `Details` / `Hide details` toggle (no duplicate `Close details`), and each keeps its own Activity expanded state. Active keeps a single open detail, placed as the Active/queued card rule below defines (it supersedes the earlier upper-panel placement for a listed Active job): opening another Active job's details replaces it. When an open History job moves to Active after Retry (also when SSE or a refresh reports it), its details follow it and replace the previous Active detail. A replaced Active detail is closed and does not come back by itself. A replaced History detail whose row is not loaded (the refresh fallback below) stays selected but hidden, keeping its Activity and expanded state; it returns inline when its row returns and is not put back on top when the new upper detail closes. The other open History details stay. When a refresh drops several open History rows and the upper panel is free, only the most recently opened of them is shown there with `Close details`; the others stay selected (also when the upper panel is occupied) and return inline when their row returns. Closing the upper panel, by hand or because the job no longer exists, does not bring up another hidden one until the next refresh; a returning row shows its still-open panel inline.
- **History row number, source and first-added date (approved user decision; v0.1; implemented in UI-HISTORY-ROW; timing: ARCHITECTURE §59 plan item 10; supersedes the earlier completion-date decision):** before `Details` is opened, every History row (completed, failed and cancelled alike) shows, in this order, a visible row number, its first-added date and time, and its source badge.
  - **Row number:** a contiguous frontend-only number starting at `1`, in the current displayed History order, e.g. `1.`. It continues across `Load more` and is recomputed whenever a row leaves the list. It is never a database identifier and is not stored.
  - **First-added date and time:** the job's creation time (existing `created_at`), shown on every History row including failed and cancelled ones, in the browser's local time, in the fixed numeric format `DD.MM.YYYY HH:mm` (24-hour, no seconds). It is unchanged by Retry. It is not the completion or last-update time. An invalid value is omitted.
  - **Source badge:** the existing icon-plus-text badge style (§4), shown only when the job's source URL parses as HTTP(S) and its hostname exactly equals a known host on a conservative explicit allowlist. Matching is on the parsed hostname only, never URL text, suffix, title or redirect guessing; there is no wildcard (no Bandcamp artist subdomains) and no `Other` or generic fallback. Unfamiliar or ambiguous hosts show no badge, and a guessed badge is never shown. `music.youtube.com` is YouTube Music; ordinary YouTube hosts (including `youtu.be` and Shorts URLs) are YouTube.
  - No API, backend, request, sorting or lifecycle change; as of UI-HISTORY-ROW, Active rows and details behaviour were unchanged (the later Active details placement is the Active/queued card rule below).
- **Active/queued details in their own card (approved user decision; v0.1; implemented in UI-QUEUE-ACTIVE-DETAIL, frontend only; authoritative for Active details placement; supersedes the upper-panel placement of Active details in the two rules above while the job's card is listed):** `Details` on an active or queued job expands that job's own card instead of a duplicate upper panel while the card is present. The card's `Details` / `Hide details` button is its single toggle (no `Close details` inside the card). At most one active/queued detail is open at a time: opening another one, or an open History job moving to Active (Retry, SSE or refresh), replaces the previous open Active detail (which is closed and does not come back by itself) and never closes unrelated visible History details; a History detail that moves to Active follows its row into the card once the card is listed. When a visible Active detail's job finishes and its row is in History, the details follow into that History row and stay open. An Active job whose card is not yet listed (for example right after Retry or an SSE update) keeps its upper panel with `Close details` and Retry access until the card is listed, then moves into the card (keyboard focus that was inside the old panel is restored to the matching control, such as the Activity toggle, in the new one only when nothing else has taken focus meanwhile); the existing single fallback surface where there is no row is kept, and no ID is ever shown twice. **Coexistence (approved user decision):** an already-open History detail whose row is not loaded (the refresh fallback) may stay in the upper panel while a different Active/queued detail is visible inside its own card; opening such an Active card does not hide that History fallback. Multiple History details, the most-recent eligible History fallback chosen at a refresh, no automatic promotion after a manual Close or a 404, the Retry transitions of a History detail, and each detail's Activity expanded state (kept across placement changes) are unchanged; Retry, Cancel and Activity controls are unchanged apart from where the details are shown.
- **Failed staging (approved):** Clear History also deletes the staging data of the failed jobs it clears. There is no automatic staging deletion at the moment of failure.
- **Cancelled single Retry (approved; implemented in Q2; smoke status: STATE.md):** every cancelled single job — in history or cancelled while queued, including jobs cancelled before Q2 — gets an explicit Retry from Queue and New Download. A cancelled single job keeps its partial staging; Retry continues from it when a valid partial exists and the source supports it, otherwise it starts from scratch. Resumption happens only through an explicit user Retry, never automatically. A successful finish still removes the job staging; no partial post-processing output is ever published (ARCHITECTURE §20, §59).
- **Partial failure (approved; supersedes the earlier open byte-estimate question):** when some jobs cannot be cleared, the result is a short `N jobs could not be deleted` summary plus Activity detail; no byte/space amounts are reported.
- The clear endpoints do not exist yet (the bulk backend is built from scratch in Q3); the planned technical contract is the Q3 technical contract in ARCHITECTURE §59.

**Clear History (approved product decision, user-settled 23 Nov; planned, not implemented):**

- One bulk action with one preview and one confirm. The preview shows only the number of jobs that would be deleted: no job list, no space/byte estimate.
- Default selection: completed and failed jobs (single and collection). `include_cancelled` is OFF by default; when checked, cancelled single and collection jobs are included too.
- Confirm deletes only jobs that were in that preview and are still eligible when they are deleted. A job that was Retried, changed status, newly finished, or whose record is already gone since the preview is skipped silently, even if it returned to a terminal status before the confirmed action ran: it is not deleted, not counted as a failure, and no re-confirmation is asked for that reason alone. Jobs that became eligible after the preview are never added.
- For each deleted job the job record, its collection child records, its staging data (failed jobs always; cancelled jobs only when `include_cancelled` was checked) and its Activity history are removed. There is no separate success Activity record.
- Result: on success the real number of deleted jobs is shown. When some confirmed, still-eligible jobs cannot be deleted, the result is `N jobs could not be deleted`; those jobs stay visible and, when the database can still be written, their Activity shows a short detail (best effort; no file paths, no raw error text).
- Never touched: Library media files and catalog records, active and queued jobs. There is no per-job DELETE, no filesystem scan for unknown/orphan staging, and no byte calculation.
- Current behaviour: a cancelled single job is retryable and keeps its partial data (Q2, implemented; smoke status: STATE.md); a cancelled collection can be retried and resumes (unchanged). Q2 is plan item 1 and Clear History (Q3) plan item 3 in ARCHITECTURE §59; Q3 is a separate task from the finding 3 naming work.

**Clear History storage threat model:** Protect against invalid or miscomputed staging paths, staging and Library/Plex roots that are the same or nested (including aliases), and symlinks inside staging; never follow such symlinks during deletion. Library/Plex access paths that pass through staging are rejected even when the roots themselves are not nested. External filesystem or mount changes during deletion are out of scope. Stop the application before changing storage roots, aliases, or mounts. This does not relax in-app Retry/Cancel coordination or Library protection. **Deployment boundary (approved):** supported Clear History deployments require the host source of the staging root to be distinct from, and not nested in either direction with, each Library/Plex bind source, on case-sensitive host filesystems. This is not a rule about media sources relative to one another. Do not bind the same source or nested host sources for staging and a Library/Plex root, even when the container paths look separate. The application rejects the overlaps it can detect before deletion; it does not guarantee that every host backing relationship is detectable. Undetectable host relationships are an operator deployment precondition.

**Progress display (approved; planned, not implemented).** Conversion shows its real progress percentage; when it is unknown the bar is indeterminate. Source transfer at 100% is not conversion at 100%, and no smoothing is promised. Observed, unfixed (finding 7): during conversion the UI showed 100% for minutes while ffmpeg ran at about 1000% CPU.

Example:

```text
ACTIVE

Led Zeppelin IV
4 / 8 tracks
61%
8.1 MiB/s

QUEUED

Video ABC
Playlist XYZ

FAILED

Video DEF
[ Retry ]
```

The architecture should support a configurable concurrency limit.

A conservative default concurrency value may be used initially.

For playlist/album jobs, preserve the real completed, failed, and total selected-item counters. A terminal mixed result with some completed children and at least one failed child has parent state `failed`; there is no new partial-success state. Completed children and their outputs remain valid and must not be repeated. Child-specific failure reasons remain inspectable; a parent `partial_failure` error code may summarize this mixed result but is not a job state.

Parent Cancel cancels active child work and prevents not-started children from running, without touching completed children. Parent Retry reruns only failed, cancelled, or incomplete children; completed children are not downloaded again. Per-child Cancel / Retry UI is out of scope for v0.1. When all selected children have failed, the parent is `failed` with stable `all_children_failed` error semantics: that parent error code is stable whether the child failure reasons are homogeneous or heterogeneous, child-specific reasons and error counters remain inspectable, and neither the first/last child error nor `partial_failure` is substituted. Parent Retry is enabled only when at least one retry-eligible failed, cancelled, or incomplete child exists; the locked child retry-eligibility classification is recorded below; exact error message wording, schema migrations and new public API surface remain outside that classification. When parent cancellation races with child failure, precedence is decided by durable state only: if the Cancel request is persisted before the parent's terminalization transaction, the parent is `cancelled`; if a failure terminal was committed first, the parent remains `failed` and a later Cancel cannot supersede it. In-memory event timing is never the decision source, and completed children and their outputs remain immutable. Shutdown policy and durability/data-schema choices remain outside this product paragraph.

M5 implementation status: collection dispatch, durable Parent Cancel, Retry, startup recovery and
orderly shutdown settlement are implemented. The contracts below remain authoritative; M5 passed
independent milestone review and fresh full quality gates and is accepted.

Locked parent Cancel lifecycle decisions (implemented contract): after a durable Parent Cancel acceptance and the full attempt-owned drain, queued or active children (the active states analyzing, downloading, post_processing, finalizing) become `cancelled` in one atomic settlement; existing failed child states and reasons and the failed counter remain real, completed children, their outputs and catalog entries stay immutable, and the settlement derives the actual total/completed/failed N/C/F with no new cancelled counter. The all-completed precedence is expressly confined to all selected children completed: when every selected child's completion is already durably committed (a nonempty all-completed selected set) and the parent success terminal is not yet committed, a committing Cancel marker settles the parent as `completed`, not `cancelled` — children win — while a success terminal committed first rejects a late Cancel. This decision is not an extension of the narrow F >= 1 failure-race precedence, which stays locked: a Cancel request persisted first yields `cancelled`, a failure terminal committed first leaves the parent `failed`. NULL-marker child claim/forward/progress/completion predicates remain unchanged, no completion or catalog insert is permitted after the marker, and the marker is not cleared on success. This paragraph defines no helper design, new API, message wording, retry eligibility, or error reset.

**Locked collection Retry eligibility (implemented contract).** User-locked product decisions implemented by the collection Retry lifecycle: all cancelled children are retry-eligible regardless of their persisted reason or error code. Parent Retry is permitted only on a terminal failed or cancelled collection parent; completed, queued/active and unknown/corrupt parents reject Retry. After the full old-attempt drain, old-attempt children in queued, analyzing, downloading, post_processing, or finalizing count as incomplete and are retry-eligible, and the queued state is prepared inside the same successful atomic retry/reset, not persisted as a new status. For failed children, a known persisted error code stays authoritative against the existing `job_error_code_retryable` list, which is not broadened; a missing or unknown persisted code is ineligible, and transient `JobError.retryable` never overrides the persisted code classification, so no new persisted override is introduced. Parent retry eligibility is the existence of at least one retry-eligible child, never the aggregate parent error code. Completed children and their outputs stay immutable and are never rerun, even after Library deletion; the retry settlement preserves the actual N/C counters with no new cancelled counter, and there is no requirement to reset all ineligible children or reclassify unknown/corrupt entries. This paragraph defines no API, migration, recovery, or shutdown design; recovery normalization and shutdown remain outside this contract.

**Locked collection startup recovery precedence (implemented contract).** User-locked product decision implemented by collection startup recovery: when startup recovery finds a previously active locked collection parent whose full nonempty actual selected child set is already committed with statuses only completed or failed, actual settled child facts win before interruption normalization — all completed (C = N, F = 0) settles the parent `completed`; F = N settles it `failed` with stable `all_children_failed`; C > 0 with F > 0 and C + F = N settles it `failed` with `partial_failure`. This precedence is evaluated before the active→interrupted failed-child normalization and is not generated by it; cached parent counters and event timing are never decision inputs. Existing completed catalog entries and outputs and persisted failed child reasons stay immutable, and the settlement uses the actual N/C/F with no synthesized counts or fabricated partial failure. Recovery decisions are applied before new child claims; an already-terminal parent is unchanged, and a normal queued parent with a NULL marker remains queued. When a persisted Cancel marker exists on a queued/active parent, the locked Parent Cancel matrix applies unchanged (pending/queued/active children become `cancelled`, failed/completed children stay immutable, all-completed children win) and the marker is never cleared at startup. Without a marker, the existing interruption normalization stands: the interrupted active child becomes `failed` with `interrupted_by_restart`, queued children are unchanged, existing failed/completed children are preserved, and the parent becomes `failed` with `interrupted_by_restart` and real atomic N/C/F (see ARCHITECTURE §21). This paragraph records only the settled child facts precedence for user-selected locked collections; cancelled children under a NULL marker, unknown/empty/corrupt sets, terminal, durability and state handling, and auto-resume/Retry/shutdown policy stay unsupported and separately scoped.

**Locked collection orderly shutdown settlement (implemented contract).** User-locked product decision recorded now with
ARCHITECTURE §19 and the §21 note below: on a normal orderly shutdown, `queue_manager.stop()` stops new
claims, awaits the full drain of collection attempts and ongoing API Cancel/Retry operations (including
probes, downloader/merge processes, storage-gate helpers, callbacks, owned transactions and session
close), and then commits collection durable settlement using the already locked startup recovery matrix
before it returns; only after `queue_manager.stop()` returns does `engine.dispose()` close the database. No
new recovery matrix is introduced. The settlement applies the locked branches as-is: a nonempty selected
child set already committed with statuses only completed or failed settles from actual facts with normal
precedence before interruption normalization (all completed (C = N, F = 0) → `completed`; F = N →
`failed`/`all_children_failed`; C > 0 with F > 0 → `failed`/`partial_failure`); a pending actual active child
becomes `failed`/`interrupted_by_restart` and the parent `failed`/`interrupted_by_restart` with real atomic
N/C/F; queued siblings are unchanged; and a committed Cancel marker keeps the locked Cancel matrix authoritative
with the marker never cleared. No callback or runtime event timing is a decision input, and no synthetic
User Cancel marker is produced. Existing durably terminal parents stay unchanged, and completed outputs,
catalog entries and persisted failed reasons are preserved. Unclaimed queued jobs are not interrupted
merely by a shutdown: a queued parent without a marker remains queued, and an already committed Cancel
obeys the existing Cancel contract — no ignore-marker behaviour is invented. The full owned drain is
mandatory and technical, recorded per the existing pattern: the database stays open until settlement operations
finish, and the SQL writer and lifecycle locks are held outside process/helper waits to avoid a stop-phase
deadlock; no new coordinator API or implementation design is introduced. Existing single-job shutdown is
unchanged; this is a collection-only decision. Not chosen and unsupported: unknown/corrupt/empty child
sets, cancelled children under a NULL marker, any new status/API/migration, auto-resume or Retry on shutdown,
and any new durability guarantee for SIGKILL or unbounded force-kill behaviour. If the orderly shutdown
cannot finish or commit its settlement, no completed state is claimed and the existing full startup recovery
applies at the next startup — this adds no timeout policy. Collection orderly shutdown settlement and
production dispatch are implemented and accepted with M5.

---

# 18. Activity Panel

Every active or completed job should expose a collapsible Activity panel.

Collapsed by default:

```text
Activity ▸
```

Expanded:

```text
Activity ▾

14:42:11 Analyzing URL
14:42:12 YouTube detected
14:42:13 8 items found
14:42:15 Download started
14:42:28 Post-processing
14:42:31 Saved to Plex Music
```

The v0.1 panel should show clean, structured, human-readable activity events.

It should not simply dump unrestricted process output directly into the UI.

Sensitive information must not be exposed through logs.

**Metadata and cover-art progress labels (approved, v0.1 plan; implemented in UI-ACTIVITY-TAG-PROGRESS):** after M6.7 closes, the v0.1 UI package adds these Activity progress lines for a single download and for each collection child. They appear only when the step actually starts:

- text metadata tags actually being written: `Writing metadata`;
- cover art actually being embedded: `Embedding cover art`;
- both happening in the same step: one combined line, `Writing metadata and embedding cover art`.

In a collection the line must identify the relevant track (child item), so the reader can tell which track it refers to.

No cover-art line appears when there is no image, when an existing cover is kept, or when the format does not support cover embedding. If text tags are still actually written in those cases, `Writing metadata` is shown; if neither metadata nor cover art is written, no new line appears and the existing finalization continues as today.

For a broken or unprocessable image, the existing warning and fallback are unchanged.

It does not add advanced logs, raw process output, API changes or flow changes.

Possible transport mechanisms such as WebSocket or SSE will be determined in the technical architecture.

---

# 19. Advanced Logs — NOT v0.1

Future versions may extend Activity into:

```text
[ Activity ▼ ]

○ Simple
● Detailed
```

Detailed mode may expose sanitized `yt-dlp` and FFmpeg information.

Possible future capabilities:

- INFO/WARNING/ERROR filtering
- raw-ish logs
- Copy Log
- Download Log
- debug information

This must not block the v0.1 release.

---

# 20. Library

Downloader must contain a Library page.

The Library represents downloads known to the application whether their physical location is:

- App Library
- Plex Music
- Plex Videos

Example columns (the first three are the planned list-row elements defined in the Library list row decision below):

```text
Row number
First added
Source badge
Name
Type
Size
Format
Location
Path
```

Example:

```text
1.
27.09.2026 14:20
[YouTube]
Led Zeppelin IV
Album
386 MB
M4A
Plex Music
/media/music/Led Zeppelin/Led Zeppelin IV/
```

**Library list row (approved user decision; planned, not implemented; same semantics as the History row in §17):** each Library list row shows its row number; it shows the first-added date and time only when that value is valid and available, and the source badge only when the source is a known host. The order is row number, first-added date and time, source badge.

- **Row number:** a contiguous frontend-only number `1.`, `2.`, `3.` in the current displayed frontend order. It is recomputed after a removal and continues across `Load more`. It is never stored and is not a database identifier.
- **First-added date and time:** the first queue addition time of the originating download job (its `created_at`, as for History in §17), in the browser's local time in the fixed format `DD.MM.YYYY HH:mm` (24-hour, no seconds). It is unaffected by Retry. The Library-added time, the completion time, the download date and any other date are never substituted; when the originating job's time is unavailable or invalid it is omitted.
- **Source badge:** the existing icon-plus-text badge, shown only when the source hostname exactly and confidently matches a known host under the §17 rules (parsed hostname only, no guessing, no wildcard, no `Other` or generic fallback); otherwise it is omitted.
- This decision changes no Library detail field and no other Library requirement, and records no design, API, migration or release timing.

Selecting a Library item should reveal additional information such as:

- title,
- thumbnail/artwork,
- original URL,
- platform,
- extractor/source,
- download date,
- final file size,
- audio/video format,
- bitrate/resolution where relevant,
- physical path,
- playlist/album membership.

Observed gap (user-transferred spec audit, not re-verified here): the Library detail does not yet show thumbnail/artwork, extractor/source and playlist/album membership. These detail extras (M9-L) are deferred to **v0.2**; membership depends on the M6.6 grouping decision (also v0.2). v0.1 shows the detail fields that exist today.

**Library list load retry (approved behavior):** when a Library list load fails and there is no page data yet, Retry re-requests the page; while that request is in flight Retry is replaced by the "Loading library…" status (no second Retry is offered), and on recovery keyboard focus moves to the page heading. This applies only to a failed Library list without page data, not to other retries.

---

# 21. Library Deletion Model

Two distinct operations are required (their UI is the single Delete dialog described at the end of this section).

## Remove from Library

Deletes the application's database/library record.

The physical media file remains untouched.

## Delete File

Deletes the actual media file from disk.

The target is one physical copy, selected through its Library entry, never a client-supplied filesystem path.

If another catalog entry references the same physical file path, the file is not deleted: the operation is blocked and the reason is reported. The file may be deleted only when the selected copy is the only reference; the physical file and that copy's catalog record are then deleted together, and deleting the last copy also removes the Library item.

This action must require explicit confirmation.

The interface must make the difference between these operations obvious.

**Single Delete dialog (approved user decision; implemented, M7-LibraryDelete).** This replaces the earlier requirement of two separate UI actions, and `Remove from Library` is no longer unconfirmed. The Library item detail has one item-level `Delete` entry; there are no per-copy delete buttons. It opens one Delete dialog; the two backend operations above stay separate and are never chained:

- Every open from the `Delete` entry starts fresh with `Also delete files` OFF. (A Retry open is the fixed-target confirmation described below, not a fresh entry.) Cancel or Escape sends nothing, changes no other state (an earlier notice or an unresolved read-only refresh and its Retry stay) and returns focus to the control that opened the dialog.
- OFF: confirm runs only the catalog removal (Remove from Library), even when the item has several copies; the dialog says the file on disk stays.
- ON: exactly one physical copy must be chosen, by catalog copy ID (never a path). The sole copy is chosen automatically only when it is the item's only copy and the option is turned on; with several copies nothing is preselected. With no choice there is no confirm. Turning the option off clears the choice. If the item has no copy that may be deleted, the option is disabled.
- ON confirm sends exactly one Delete File request for that item and copy ID. It never also removes the catalog entry and never falls back to it on failure. When other copies exist, the dialog and the result tell the user they stay.
- Physical retry: only a failure the server reports with one of the exact existing outcomes that guarantee nothing changed (target changed, storage delete failed, database busy, database failed) offers Retry. Retry opens a confirmation fixed to the original item and copy: it offers no other copy and no catalog-only action, needs a fresh confirmation, and cannot be submitted when the current item details no longer show that copy (the copy is never added back from an earlier view).
- Known refusals (shared or unverifiable reference, missing or invalid target, unknown item or copy) offer no destructive retry; while the error is shown that copy is not offered as a target. The guard is not bypassed.
- Unknown result: a network failure, an untyped or unrecognised error (even one flagged retryable), or a catalog commit failure after the file was deleted may already have removed the file. It offers no destructive retry; it offers a read-only check of the Library state (one read, never a delete). That item and copy stay blocked as a Delete File target in this browser session (in memory, until the page is reloaded), across item selection, leaving and returning to Library, rerenders and operations on other copies. A check that still lists the copy does not unblock it, because the file may already be gone. Other copies stay deletable by explicit choice.
- A failed catalog-only removal may be retried directly, because it does not touch files. A failed Library refresh after a successful file delete retries only the read.
- Shared-path message (finding 4): the shared-reference 409 tells the user to remove the other Library entries that reference the file first. Code, status and non-retryability are unchanged, and the message names no path. This explains the guard and is not a bypass.

## Library multi-selection delete (approved user decision; v0.2; planned, not implemented)

The user can manually select several Library items and confirm once. The single-item behaviour and safety checks above stay unchanged.

- Default (catalog-only): confirm removes only the selected catalog entries and leaves every file on disk.
- Optional physical delete: the confirmation lists the exact copies of the selected items, grouped by destination. The user explicitly chooses which copies to delete; Plex copies are never preselected. App Library and Plex copies may both be chosen in the same confirmation.
- Unselected copies remain. In this mode an item disappears from the Library only when its last physical copy is deleted.
- Failures are displayed separately from successes.
- There is no `Clear All`.

---

# 22. Main Screens

v0.1 should contain approximately the following primary sections:

```text
New Download
Queue
Library
Settings
```

Placeholder pages (approved; planned, not implemented): menu entries for pages that are still placeholders stay visible with a "not built yet" label (user wording "Henüz yapılmadı"; final UI string is an implementation detail). The UI is not changed by this record; timing is in ARCHITECTURE §59 M6-Q.

A separate Platforms screen is not required unless later justified.

Platform selection belongs primarily to New Download.

---

# 23. Settings

Initial settings may include:

- App Library filesystem path
- Plex Music path
- Plex Videos path
- maximum concurrent jobs
- default conflict behaviour
- default download preferences where appropriate

Advanced settings should remain limited in v0.1.

Current status (observed; user-transferred spec audit): the Settings page is an 8-line placeholder and configuration is environment-only; there is no settings endpoint, model or table. The list above is the long-term direction; v0.1 scope is narrowed by the approved plan below.

**Settings plan (approved user decision; planned, not implemented; ARCHITECTURE §47, §59):**

- v0.1 delivers a read-only Settings page (S1) at the M7 opening, validated against the M7 target: it shows the effective Compose/environment values, which destinations are configured, and the stored startup write-check result. Viewing Settings never runs a new check and changes nothing, and S1 shows no probe result before the startup probe exists (not designed here).
- At startup the application test-writes and deletes a small file in each configured target and staging folder. Success is silent; a failure shows a persistent banner. The result reflects permissions at that moment only and does not guarantee future writes.
- Editable, saved settings (S2) are post-v0.1 (§33). Until then settings are changed through Compose/environment, and in-app defaults are fixed.
- v0.2 adds a browser-local `Remember last format selection` switch (§6); it is stored in the browser, not a server setting and not S2.
- An optional welcome screen is post-v0.1.

---

# 24. Authentication

v0.1:

- No application login.
- Designed for trusted private network access, primarily Tailscale.

Architectural requirement:

Authentication must be reasonably addable later without rewriting the entire product.

Business/domain logic should not assume forever that only one unauthenticated global user can exist.

Do not build a full unused authentication system in v0.1.

---

# 25. Cookie / Authenticated Source Support

Browser cookies, account sessions, and authenticated media-source workflows are NOT part of v0.1.

If media requires authentication, the application should return an appropriate user-facing error.

Cookie/session support is explicitly reserved for a later iteration.

---

# 26. Persistence

Application state must survive container restarts.

Persistent data includes at minimum:

- Library database
- queued/completed job records where relevant
- application settings
- App Library media
- logs/activity history where retained
- download state needed for reasonable recovery

SQLite is sufficient for v0.1.

---

# 27. Staging

Downloads should not be written directly into Plex's final library location while incomplete.

Recommended workflow:

```text
yt-dlp
   ↓
staging/
   ↓
FFmpeg / metadata / artwork / rename
   ↓
successful completion
   ↓
final destination
```

Incomplete `.part`, temporary, or failed files should remain outside the Plex library.

---

# 28. Technology Direction

Expected v0.1 stack:

## Backend

- Python
- FastAPI
- yt-dlp
- FFmpeg
- SQLite

## Frontend

- React
- TypeScript

A lightweight modern frontend build system may be used.

## Deployment

- Docker
- Docker Compose
- persistent bind mounts / volumes
- Tailscale/private reverse proxy environment

The detailed technical architecture will be documented separately in `ARCHITECTURE.md`.

---

# 29. Repository Direction

Expected monorepo structure:

```text
downloader/
├── PRODUCT_SPEC.md
├── ARCHITECTURE.md
├── AGENTS.md
├── backend/
├── frontend/
├── tests/
├── compose.yml
└── README.md
```

This structure may be adjusted by the architecture phase if there is a clear technical reason.

---

# 30. First Vertical Slice

The first implementation milestone should NOT attempt to implement the entire product.

The first complete vertical slice should support:

```text
Paste URL
    ↓
Analyze with yt-dlp
    ↓
Display detected source
    ↓
Display real available formats
    ↓
Choose one format
    ↓
Download
    ↓
Display progress/activity
    ↓
Save to App Library
    ↓
Display result in Library
```

This slice must work end-to-end before adding the more complex destination and playlist functionality.

---

# 31. v0.1 Required Capabilities

The v0.1 release target includes:

- Dockerized web application
- responsive web interface (basic phone usability; further mobile polish is v0.2)
- basic mobile-friendly operation
- Tailscale/private-network usage
- ~~platform dropdown~~ and ~~manual platform override~~ — removed by the implemented v0.1 dropdown removal (§4)
- automatic platform detection (Auto Select) with the Media Preview source badge (§4)
- URL analysis
- yt-dlp-compatible sources
- extractor failure messages
- audio/video selection
- source-derived quality options
- no fake upscaling
- single-item downloads
- playlist/album support
- playlist item selection
- FFmpeg post-processing
- App Library destination
- Plex Music destination
- Plex Videos destination
- ~~Download to this device~~ — moved to v0.2 (M8; §11)
- optional Keep a Copy in App Library
- queue (a real Queue page with active/queued/history, Cancel/Retry and Clear History; §17, planned in M6-Q)
- progress
- cancel
- retry
- failure states
- basic Activity panel
- SQLite-backed Library/history
- physical file size
- download date
- path information
- meaningful music naming
- meaningful video naming
- media metadata
- conflict handling
- Remove from Library (single Delete dialog, `Also delete files` OFF by default; §21, implemented)
- Delete File with confirmation (same dialog, option ON, one chosen copy; §21, implemented)
- persistent application state

---

# 32. Explicitly Out of Scope for v0.1

Do not implement these unless the product specification is deliberately revised:

- application user accounts
- login screen
- public internet deployment
- cookies / authenticated-source integration
- automatic extractor health checks
- extractor uptime/history dashboard
- Simple/Detailed advanced Activity modes
- unrestricted raw process logs
- Plex API integration
- explicit Plex scan triggering
- full channel/profile downloads
- per-item output profiles for collection jobs
- per-child Cancel / Retry UI
- existing Library bulk conversion/reprocessing
- scheduled downloads
- subscription synchronization
- Watch Later synchronization
- browser extension (Link Grab is v0.2; §33)
- native iOS application
- native Android application
- Redis
- Celery
- Kubernetes
- artificial media upscaling

---

# 33. Future Backlog

These ideas are intentionally preserved for later iterations:

## Authentication
Optional login and multi-user support.

## Authenticated media sources
Cookie/session support for sources requiring authenticated access.

## Advanced Activity
Simple/Detailed/raw-ish logging modes.

## Startup sound
A startup sound is envisioned to add character to the app; the user will design it later.

## PWA / Share Target
Allow mobile users to use:

```text
YouTube
→ Share
→ Downloader
```

and automatically populate the URL.

## Browser Extension
Future idea beyond the first Link Grab scope below (not approved scope): quickly send the current page/media URL to Downloader.

**Link Grab (approved user decision; v0.2; planned, not implemented).** First scope: one desktop browser, personal install. The extension sends the actual currently playing YouTube Music track to the Downloader preview. When that track cannot be determined, it does not silently send the album, mix or current tab instead; it reports that the track could not be determined. It never starts a download automatically. Acceptance: proven on a track playing inside an album or mix. No browser choice and no store publication commitment is made here.

## Plex API Integration
Possible explicit library refresh/scan.

## Large Collection Workflows
Channels, profiles, subscriptions, and other potentially very large collections.

## Existing Library Conversion / Reprocessing
Bulk conversion or reprocessing of already downloaded Library media, file-upload conversion and per-child output profiles are separate from new-job conversion and remain future work.

## Scheduled Downloads
Run defined download jobs automatically.

## Advanced Queue Infrastructure
Redis/Celery or another distributed job system only if actual scale/reliability needs justify it.

Do not introduce this infrastructure preemptively.

## Editable Settings (post-v0.1; approved deferral)
Saved, in-app editable settings (former M9 S2a/S2b/S2c: database-backed settings, validated changes including concurrency, and Settings UI defaults), plus an optional welcome screen. v0.1 uses Compose/environment configuration with a read-only Settings page (§23).

## Theme selector (v0.2; not v0.1)
A Light / Dark / System theme choice remembered in the browser is deferred to v0.2. The app already follows the system light/dark preference; the manual choice is not implemented.

## Clip downloads and subtitles (post-v0.1 proposal; not v0.1 required)
Suggestions only, not approved scope and not v0.1 required: clip download through yt-dlp `download_ranges` with a two-handle slider plus time boxes; subtitles as none / embed / sidecar with a language choice.

## Authorized DRM Licensing / Decryption Integration
Post-v0.1 research/evaluation item only. Integration with an official, provider-supported DRM licensing/decryption path would be considered only for content the user is validly licensed to access and explicitly permitted to save/download, and only after upfront technical, legal, and provider-compatibility feasibility evaluation. No supported-provider guarantee, provider list, or implementation design is committed here. This must not become DRM circumvention, key extraction, or protection bypass; the existing no-circumvention principle remains.

---

# 34. UX Requirements

The interface should be:

- responsive,
- usable from a phone (basic usability in v0.1; mobile polish is v0.2),
- understandable without `yt-dlp` knowledge,
- clear about current job state,
- conservative about destructive actions,
- explicit about errors,
- transparent about conversion versus genuine source quality.

Users should normally be able to complete a download without seeing a terminal.

The terminal-like Activity view is optional supporting information, not the primary interface.

---

# 35. Acceptance Criteria for v0.1

The product is considered functionally ready for v0.1 when a user can:

1. Open Downloader from a phone or desktop browser over the private network.
2. ~~Leave Platform set to Auto Select.~~ Rely on automatic platform detection (the manual dropdown is removed by the implemented v0.1 UI package item; §4).
3. Paste a supported media URL.
4. Analyze the URL successfully.
5. See the detected media and source information.
6. Choose from valid source-derived download options.
7. Add the job to the queue.
8. Observe meaningful download progress.
9. Expand Activity and understand what the job is doing.
10. Complete a download successfully.
11. Save media into App Library or configured Plex destinations.
12. ~~Download the prepared media to the current browser/device.~~ Moved to v0.2 (M8; §11).
13. Download a selected subset of a playlist/album.
14. View the completed media inside Library.
15. Inspect its size, date, location, format, and path.
16. Retry a failed job.
17. Cancel an active job.
18. Remove an item from Library without deleting its file (Delete dialog, option OFF; §21).
19. Explicitly delete a physical file after confirmation (Delete dialog, option ON; §21).
20. Restart the Docker application without losing persistent Library state.

Release gate: this functional readiness is complemented by a one-time v0.1 Release Security Hardening / Audit stage (ARCHITECTURE section 59), run after the v0.1 feature plan (ARCHITECTURE §59 plan items 1–10) and before final v0.1 release acceptance; unresolved validated Critical/Important security findings block the release.

---

# 36. Development Rule

Do not attempt to implement all features in one agent task.

Implementation should proceed as small, testable milestones.

Each milestone should:

1. have clearly defined scope,
2. preserve existing working behaviour,
3. include relevant tests,
4. pass lint/type/build checks,
5. be reviewed before starting the next major capability.

The specification is the product source of truth.

If implementation decisions conflict with this document, either:

- change the implementation, or
- explicitly update this specification after deciding that the product requirement itself should change.
