import browser from 'webextension-polyfill'
import MarkdownIt from 'markdown-it'

const defaultValidateLink = new MarkdownIt().validateLink
const PRIVATE_IPV4 = /^(10|127)\.|^192\.168\.|^172\.(1[6-9]|2\d|3[01])\./
const IPV4 = /^\d+\.\d+\.\d+\.\d+$/
// hosts the browser may not have turned into dotted IPv4 addresses, but Windows reads as one (file://134744072/)
const NUMERIC_HOST = /^(0x[0-9a-f]*|\d+)$/i

export type FileOpenResult =
  | { ok: true }
  | { ok: false, reason: 'external-host' }
  | { ok: false, reason: 'no-access' }
  | { ok: false, reason: 'reload-required' }
  | { ok: false, reason: 'error', detail: string }

export function isFileLink(url: string): boolean {
  return url.trim().toLowerCase().startsWith('file:')
}

// Keeps markdown-it's default validateLink, which blocks javascript:, vbscript:, file: and data: (except images),
// and only lets through file: links that stay in the local network.
export function validateLink(url: string): boolean {
  return isFileLink(url) ? isLocalNetworkFileLink(url) : defaultValidateLink(url)
}

// Opening a file: link to a network share (file://server/doc.pdf) makes Windows connect to that server and send it the
// user's credentials. So only links that can't reach a server outside the local network are allowed: local files and
// mapped drives, servers with a single-label name (file://server/...) and private IPv4 addresses.
export function isLocalNetworkFileLink(url: string): boolean {
  // escaped slashes and backslashes could still become a network path (\\server\...) when the file is opened
  if (/%2f|%5c|\\/i.test(url)) {
    return false
  }
  try {
    const parsed = new URL(url.trim())
    // browsers don't parse extra slashes the same way, so the server is looked for both in the parsed URL and in the
    // text of the link
    const hosts = [parsed.hostname, shareHost(parsed.pathname), shareHost(url.trim().replace(/^file:/i, ''))]
    return hosts.every(isLocalNetworkHost)
  } catch (e) {
    return false
  }
}

// Chrome on Windows opens a path that starts with two or more slashes and no drive letter as a network path:
// file:////server/x and file://localhost//server/x open \\server\x
function shareHost(path: string): string {
  const name = path.match(/^\/\/+([^/?#]*)/)?.[1] ?? ''
  return /^[a-z][:|]$/i.test(name) ? '' : new URL('file://' + name).hostname
}

function isLocalNetworkHost(host: string): boolean {
  if (!host || host === 'localhost') {
    return true
  }
  if (IPV4.test(host)) {
    return PRIVATE_IPV4.test(host)
  }
  // single-label names are resolved in the local network, while names with dots, numbers and IPv6 addresses can point
  // anywhere
  return !host.includes('.') && !host.startsWith('[') && !NUMERIC_HOST.test(host)
}

// Links to file: URLs are blocked by the browser when clicked from an extension page, but tabs.create can open them
// when the user enabled "Allow access to file URLs" for the extension.
export async function openFileLink(url: string, active = true): Promise<FileOpenResult> {
  if (!isLocalNetworkFileLink(url)) {
    return { ok: false, reason: 'external-host' }
  }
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
