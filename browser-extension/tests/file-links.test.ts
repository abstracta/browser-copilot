import { describe, it, expect, vi, beforeEach } from 'vitest'

// webextension-polyfill throws when loaded outside an extension, so the browser API is replaced by mocks
const browserMock = vi.hoisted(() => ({
  extension: { isAllowedFileSchemeAccess: vi.fn() },
  tabs: { create: vi.fn() },
  runtime: { id: 'extension-id', getURL: vi.fn() },
}))
vi.mock('webextension-polyfill', () => ({ default: browserMock }))

import { isFileLink, validateLink, openFileLink, openExtensionSettings, fileUrlToPath } from '../src/scripts/file-links'

describe('validateLink', () => {
  it.each([
    'file://srv/a%20b.pdf',
    'file:///G:/x/y.xlsx',
    'FILE:///G:/x/y.xlsx',
    'https://x',
    'http://x',
    'mailto:a@b',
    'data:image/png;base64,AAAA',
    '#section',
    'relative/page.html',
  ])('accepts %s', (url) => {
    expect(validateLink(url)).toBe(true)
  })

  it.each([
    'javascript:alert(1)',
    ' JavaScript:alert(1)',
    'vbscript:msgbox(1)',
    'data:text/html,<script>alert(1)</script>',
    'data:image/svg+xml;base64,AAAA',
    'ftp://x',
    'chrome://extensions',
  ])('rejects %s', (url) => {
    expect(validateLink(url)).toBe(false)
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
