const MAX_URL_LENGTH = 2048;

function hasControlCharacter(value: string): boolean {
  for (const character of value) {
    const codePoint = character.codePointAt(0) ?? 0;
    if (codePoint <= 0x1f || (codePoint >= 0x7f && codePoint <= 0x9f)) return true;
  }
  return false;
}

function defaultOrigin(): string {
  return typeof window === "undefined" ? "http://localhost" : window.location.origin;
}

/**
 * Validate user/API supplied navigation targets at the render boundary.
 *
 * Only credential-free HTTP(S) URLs and a single-slash same-origin path are
 * returned. Invalid input is represented as null so callers can render honest
 * static text instead of manufacturing a navigation fallback.
 */
export function safeExternalUrl(value: unknown, currentOrigin = defaultOrigin()): string | null {
  if (typeof value !== "string" || hasControlCharacter(value) || value.includes("\\")) return null;

  const candidate = value.trim();
  if (!candidate || candidate.length > MAX_URL_LENGTH || candidate.startsWith("//")) return null;

  if (candidate.startsWith("/")) {
    try {
      const origin = new URL(currentOrigin);
      if (!/^https?:$/.test(origin.protocol) || origin.username || origin.password) return null;
      const resolved = new URL(candidate, origin.origin);
      return resolved.origin === origin.origin ? candidate : null;
    } catch {
      return null;
    }
  }

  try {
    const url = new URL(candidate);
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) return null;
    return url.href;
  } catch {
    return null;
  }
}
