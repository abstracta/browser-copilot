import browser from 'webextension-polyfill'

const ALLOWED_SCHEMES = ['http:', 'https:', 'mailto:', 'file:']
// same inline images markdown-it accepts by default
const ALLOWED_DATA_IMAGE = /^data:image\/(gif|png|jpeg|webp);/
const SCHEME = /^[a-z][a-z0-9+.-]*:/

export type FileOpenResult =
  | { ok: true }
  | { ok: false, reason: 'no-access' }
  | { ok: false, reason: 'reload-required' }
  | { ok: false, reason: 'error', detail: string }

export function isFileLink(url: string): boolean {
  return url.trim().toLowerCase().startsWith('file:')
}

// Replaces markdown-it's default validateLink (which blocks file:) with an explicit allow list of schemes.
// URLs without a scheme (relative paths and anchors) can't run code, so they are kept as markdown-it does.
export function validateLink(url: string): boolean {
  const normalized = url.trim().toLowerCase()
  const scheme = normalized.match(SCHEME)
  if (!scheme) {
    return true
  }
  return ALLOWED_SCHEMES.includes(scheme[0]) || ALLOWED_DATA_IMAGE.test(normalized)
}

// Links to file: URLs are blocked by the browser when clicked from an extension page, but tabs.create can open them
// when the user enabled "Allow access to file URLs" for the extension.
export async function openFileLink(url: string, active = true): Promise<FileOpenResult> {
  try {
    // Changing "Allow access to file URLs" reloads the extension, and the chats that were already open can't use its
    // APIs anymore until the page is reloaded.
    if (!browser.runtime.id) {
      return { ok: false, reason: 'reload-required' }
    }
    if (isFirefox()) {
      return { ok: false, reason: 'error', detail: 'This browser does not allow extensions to open file URLs' }
    }
    if (!(await browser.extension.isAllowedFileSchemeAccess())) {
      return { ok: false, reason: 'no-access' }
    }
    await browser.tabs.create({ url, active })
    return { ok: true }
  } catch (e) {
    return { ok: false, reason: 'error', detail: e instanceof Error ? e.message : String(e) }
  }
}

function isFirefox(): boolean {
  return browser.runtime.getURL('').startsWith('moz-extension:')
}

export async function openExtensionSettings(): Promise<void> {
  await browser.tabs.create({ url: 'chrome://extensions/?id=' + browser.runtime.id })
}

// Converts a file: URL into a path the user can paste in the file explorer:
// file://server/a%20b -> \\server\a b, file:///G:/a -> G:\a, file:///home/a -> /home/a
export function fileUrlToPath(url: string): string {
  const rest = url.trim().replace(/^file:/i, '').split(/[?#]/)[0]
  let host = ''
  let path = rest
  if (rest.startsWith('//')) {
    const pathStart = rest.indexOf('/', 2)
    host = pathStart === -1 ? rest.slice(2) : rest.slice(2, pathStart)
    path = pathStart === -1 ? '' : rest.slice(pathStart)
  }
  host = decode(host)
  path = decode(path)
  if (host && host.toLowerCase() !== 'localhost') {
    return '\\\\' + host + path.replace(/\//g, '\\')
  }
  if (/^\/[a-z]:/i.test(path)) {
    return path.slice(1).replace(/\//g, '\\')
  }
  if (path.startsWith('//')) {
    return path.replace(/\//g, '\\')
  }
  return path
}

function decode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch (e) {
    return value
  }
}
