/**
 * The text channel you last had open in each guild, so opening a guild lands
 * in a conversation rather than on "No channel selected". Per device, like the
 * volume settings: it is about where you were, not a preference to sync.
 */
const KEY = "rain.guild.lastChannel";

function read(): Record<string, string> {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

export function lastChannelOf(guildId: string): string | undefined {
  const value = read()[guildId];
  return typeof value === "string" ? value : undefined;
}

export function rememberChannel(guildId: string, channelId: string) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...read(), [guildId]: channelId }));
  } catch {
    // Storage full or disabled: landing on the first channel is fine.
  }
}
