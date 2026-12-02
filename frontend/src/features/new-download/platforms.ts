import bandcampIcon from "../../assets/platforms/bandcamp.svg";
import instagramIcon from "../../assets/platforms/instagram.svg";
import redditIcon from "../../assets/platforms/reddit.svg";
import soundcloudIcon from "../../assets/platforms/soundcloud.svg";
import tiktokIcon from "../../assets/platforms/tiktok.svg";
import twitchIcon from "../../assets/platforms/twitch.svg";
import vimeoIcon from "../../assets/platforms/vimeo.svg";
import xIcon from "../../assets/platforms/x.svg";
import youtubeIcon from "../../assets/platforms/youtube.svg";
import youtubeMusicIcon from "../../assets/platforms/youtubemusic.svg";

interface PlatformOption {
  value: string;
  label: string;
}

// Canonical platform labels; consumed through `platformLabel` only.
const PLATFORM_OPTIONS: readonly PlatformOption[] = [
  { value: "youtube", label: "YouTube" },
  { value: "youtube_music", label: "YouTube Music" },
  { value: "soundcloud", label: "SoundCloud" },
  { value: "bandcamp", label: "Bandcamp" },
  { value: "vimeo", label: "Vimeo" },
  { value: "twitch", label: "Twitch" },
  { value: "tiktok", label: "TikTok" },
  { value: "instagram", label: "Instagram" },
  { value: "twitter", label: "X / Twitter" },
  { value: "reddit", label: "Reddit" },
  { value: "other", label: "Other" },
];

// Shorts are detected as "youtube" and share its icon; "other"/unknown values
// have no entry and stay text only.
const PLATFORM_ICONS: Readonly<Record<string, string>> = {
  youtube: youtubeIcon,
  youtube_music: youtubeMusicIcon,
  soundcloud: soundcloudIcon,
  bandcamp: bandcampIcon,
  vimeo: vimeoIcon,
  twitch: twitchIcon,
  tiktok: tiktokIcon,
  instagram: instagramIcon,
  twitter: xIcon,
  reddit: redditIcon,
};

export function platformIconUrl(value: string): string | null {
  return Object.prototype.hasOwnProperty.call(PLATFORM_ICONS, value)
    ? PLATFORM_ICONS[value]
    : null;
}

// Conservative explicit allowlist of exact hostnames for History rows. No
// suffix/wildcard matching (Bandcamp artist subdomains are not listed) and no
// generic fallback: anything not listed here gets no badge.
const KNOWN_HOSTS: Readonly<Record<string, string>> = {
  "youtube.com": "youtube",
  "www.youtube.com": "youtube",
  "m.youtube.com": "youtube",
  "youtu.be": "youtube",
  "music.youtube.com": "youtube_music",
  "soundcloud.com": "soundcloud",
  "www.soundcloud.com": "soundcloud",
  "m.soundcloud.com": "soundcloud",
  "on.soundcloud.com": "soundcloud",
  "bandcamp.com": "bandcamp",
  "www.bandcamp.com": "bandcamp",
  "vimeo.com": "vimeo",
  "www.vimeo.com": "vimeo",
  "player.vimeo.com": "vimeo",
  "twitch.tv": "twitch",
  "www.twitch.tv": "twitch",
  "m.twitch.tv": "twitch",
  "tiktok.com": "tiktok",
  "www.tiktok.com": "tiktok",
  "vm.tiktok.com": "tiktok",
  "instagram.com": "instagram",
  "www.instagram.com": "instagram",
  "x.com": "twitter",
  "www.x.com": "twitter",
  "twitter.com": "twitter",
  "www.twitter.com": "twitter",
  "mobile.twitter.com": "twitter",
  "reddit.com": "reddit",
  "www.reddit.com": "reddit",
  "old.reddit.com": "reddit",
};

/** Platform value for a stored source URL by exact known hostname, else null. */
export function knownPlatformForUrl(sourceUrl: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(sourceUrl);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const host = parsed.hostname.toLowerCase();
  return Object.prototype.hasOwnProperty.call(KNOWN_HOSTS, host) ? KNOWN_HOSTS[host] : null;
}

export function platformLabel(value: string): string {
  return PLATFORM_OPTIONS.find((option) => option.value === value)?.label ?? value;
}
