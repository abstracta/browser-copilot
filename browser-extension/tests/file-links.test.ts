import { describe, it, expect, vi, beforeEach } from 'vitest'

// webextension-polyfill throws when loaded outside an extension, so the browser API is replaced by mocks
const browserMock = vi.hoisted(() => ({
  extension: { isAllowedFileSchemeAccess: vi.fn() },
  tabs: { create: vi.fn() },
  runtime: { id: 'extension-id', getURL: vi.fn() },
}))
vi.mock('webextension-polyfill', () => ({ default: browserMock }))

import MarkdownIt from 'markdown-it'
import { isFileLink, isLocalNetworkFileLink, validateLink, openFileLink, openExtensionSettings, fileUrlToPath } from '../src/scripts/file-links'

describe('validateLink', () => {
  it.each([
    'file://srv/a%20b.pdf',
    'file:///G:/x/y.xlsx',
    'FILE:///G:/x/y.xlsx',
  ])('accepts %s', (url) => {
    expect(validateLink(url)).toBe(true)
  })

  it('rejects file links to servers that may be outside the local network', () => {
    expect(validateLink('file://files.example.com/a.pdf')).toBe(false)
  })

  // links that markdown-it shows by default must keep working, and the ones it blocks must stay blocked
  it.each([
    'https://x',
    'http://x',
    'mailto:a@b',
    'tel:+59899000000',
    'ftp://x',
    'chrome://extensions',
    'vscode://file/a.ts',
    'ms-word:ofe|u|https://x/a.docx',
    'data:image/png;base64,AAAA',
    '#section',
    'relative/page.html',
    'javascript:alert(1)',
    ' JavaScript:alert(1)',
    'vbscript:msgbox(1)',
    'data:text/html,<script>alert(1)</script>',
    'data:image/svg+xml;base64,AAAA',
  ])('validates %s like markdown-it does by default', (url) => {
    expect(validateLink(url)).toBe(new MarkdownIt().validateLink(url))
  })

  it.each([
    'javascript:alert(1)',
    'vbscript:msgbox(1)',
    'data:text/html,<script>alert(1)</script>',
  ])('rejects %s', (url) => {
    expect(validateLink(url)).toBe(false)
  })
})

describe('isLocalNetworkFileLink', () => {
  it.each([
    'file:///G:/a/x.pdf',
    'file:///Users/a/doc%20prueba.pdf',
    'file://localhost/G:/a/x.pdf',
    'file://srv/share/x.pdf',
    'FILE://SRV/share/x.pdf',
    'file:////srv/share/x.pdf',
    'file://10.0.0.5/share/x.pdf',
    'file://172.16.0.5/share/x.pdf',
    'file://192.168.1.5/share/x.pdf',
    'file://127.0.0.1/share/x.pdf',
    'file:/G:/a/x.pdf',
    'file:G:/a/x.pdf',
    'file:/srv/share/x.pdf',
    'file://srv-01_a/share/x.pdf',
    'file:/Users/a/x.pdf',
    'file://srv/share.v2/first.last/x.pdf',
    'file://srv/Shared%20Docs/x.pdf',
    'file://10.0.0.5/share.v2/x.pdf',
  ])('accepts %s', (url) => {
    expect(isLocalNetworkFileLink(url)).toBe(true)
  })

  it.each([
    'file://files.example.com/share/x.pdf',
    'file://evil%2Ecom/share/x.pdf',
    'file://srv./share/x.pdf',
    'file:////files.example.com/share/x.pdf',
    'file://///files.example.com/share/x.pdf',
    'file://localhost//files.example.com/share/x.pdf',
    'file:///..//files.example.com/share/x.pdf',
    'file:///\\\\files.example.com\\share\\x.pdf',
    'file:%5C%5Cfiles.example.com%5Cshare%5Cx.pdf',
    'file:///%2F%2Ffiles.example.com/share/x.pdf',
    // Chrome on Windows also opens these as network paths
    'file:/files.example.com/share/x.pdf',
    'file:files.example.com/share/x.pdf',
    'FILE:/files.example.com/share/x.pdf',
    'file:/files%2Eexample%2Ecom/share/x.pdf',
    'file:/8.8.8.8/share/x.pdf',
    'file:134744072/share/x.pdf',
    'file:/%20134744072/share/x.pdf',
    'file:/%3F%3F/UNC/files.example.com/share/x.pdf',
    'file:///a/..//files.example.com/share/x.pdf',
    'file://8.8.8.8/share/x.pdf',
    'file://172.32.0.5/share/x.pdf',
    'file://134744072/share/x.pdf',
    'file://0x08080808/share/x.pdf',
    'file:////134744072/share/x.pdf',
    'file://[2001:db8::1]/share/x.pdf',
    'file://srv:445/share/x.pdf',
    'file://user@srv/share/x.pdf',
  ])('rejects %s', (url) => {
    expect(isLocalNetworkFileLink(url)).toBe(false)
  })
})

describe('isFileLink', () => {
  it('detects file links regardless of case', () => {
    expect(isFileLink('file:///G:/a')).toBe(true)
    expect(isFileLink('File://srv/a')).toBe(true)
  })

  it('ignores other links', () => {
    expect(isFileLink('https://x/file:')).toBe(false)
    expect(isFileLink('mailto:file@x')).toBe(false)
  })
})

describe('fileUrlToPath', () => {
  it.each([
    ['file://srv/c%20p/OC%201.pdf', '\\\\srv\\c p\\OC 1.pdf'],
    ['file:///G:/a%C3%B1o/x.pdf', 'G:\\año\\x.pdf'],
    ['file://localhost/G:/a/x.pdf', 'G:\\a\\x.pdf'],
    ['file:////srv/share/x.pdf', '\\\\srv\\share\\x.pdf'],
    ['file:///Users/a/doc%20prueba.pdf', '/Users/a/doc prueba.pdf'],
    ['file:///G:/a/x.pdf#page=2', 'G:\\a\\x.pdf'],
    ['file:///G:/100%/x.pdf', 'G:\\100%\\x.pdf'],
  ])('converts %s', (url, path) => {
    expect(fileUrlToPath(url)).toBe(path)
  })
})

describe('openFileLink', () => {
  const url = 'file:///G:/a/x.pdf'

  beforeEach(() => {
    vi.resetAllMocks()
    browserMock.runtime.id = 'extension-id'
    browserMock.runtime.getURL.mockReturnValue('chrome-extension://extension-id/')
  })

  it('opens the file in a new tab when the extension can access file URLs', async () => {
    browserMock.extension.isAllowedFileSchemeAccess.mockResolvedValue(true)
    browserMock.tabs.create.mockResolvedValue({})

    expect(await openFileLink(url)).toEqual({ ok: true })
    expect(browserMock.tabs.create).toHaveBeenCalledWith({ url, active: true })
  })

  it('opens the file in a background tab when asked', async () => {
    browserMock.extension.isAllowedFileSchemeAccess.mockResolvedValue(true)
    browserMock.tabs.create.mockResolvedValue({})

    expect(await openFileLink(url, false)).toEqual({ ok: true })
    expect(browserMock.tabs.create).toHaveBeenCalledWith({ url, active: false })
  })

  it('does not open files on servers that may be outside the local network', async () => {
    expect(await openFileLink('file://files.example.com/share/x.pdf')).toEqual({ ok: false, reason: 'external-host' })
    expect(browserMock.tabs.create).not.toHaveBeenCalled()
  })

  it('does not try to open the file without access to file URLs', async () => {
    browserMock.extension.isAllowedFileSchemeAccess.mockResolvedValue(false)

    expect(await openFileLink(url)).toEqual({ ok: false, reason: 'no-access' })
    expect(browserMock.tabs.create).not.toHaveBeenCalled()
  })

  it('reports the error when the browser refuses to open the file', async () => {
    browserMock.extension.isAllowedFileSchemeAccess.mockResolvedValue(true)
    browserMock.tabs.create.mockRejectedValue(new Error('Cannot navigate to a file URL without local file access'))

    expect(await openFileLink(url)).toEqual({
      ok: false,
      reason: 'error',
      detail: 'Cannot navigate to a file URL without local file access',
    })
  })

  it('asks to reload the page when the extension was restarted after the chat was opened', async () => {
    browserMock.runtime.id = undefined as unknown as string
    browserMock.runtime.getURL.mockImplementation(() => { throw new Error('Extension context invalidated.') })

    expect(await openFileLink(url)).toEqual({ ok: false, reason: 'reload-required' })
    expect(browserMock.tabs.create).not.toHaveBeenCalled()
  })

  it('reports an error instead of failing when the extension APIs throw', async () => {
    browserMock.runtime.getURL.mockImplementation(() => { throw new Error('Extension context invalidated.') })

    expect(await openFileLink(url)).toEqual({ ok: false, reason: 'error', detail: 'Extension context invalidated.' })
  })

  it('reports an error in Firefox, which does not open file URLs from extensions', async () => {
    browserMock.runtime.getURL.mockReturnValue('moz-extension://extension-id/')

    expect(await openFileLink(url)).toMatchObject({ ok: false, reason: 'error' })
    expect(browserMock.tabs.create).not.toHaveBeenCalled()
  })
})

describe('openExtensionSettings', () => {
  it('opens the extension details page', async () => {
    browserMock.tabs.create.mockResolvedValue({})

    await openExtensionSettings()

    expect(browserMock.tabs.create).toHaveBeenCalledWith({ url: 'chrome://extensions/?id=extension-id' })
  })
})
