/**
 * Return a path on this site, or "/" if the value could lead somewhere else.
 *
 * Browsers read "\\" as "/" and drop control characters, so "/\\evil.com" and
 * "/<tab>/evil.com" would otherwise leave the site.
 */
export function getSafeRedirectPath(redirect: string | null): string {
  if (!redirect || !/^\/(?!\/)[^\\\u0000-\u001f]*$/.test(redirect)) {
    return "/";
  }
  return redirect;
}
